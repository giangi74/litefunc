[LiteFunc](../README.md) · [Italiano](nomad.it.md)

# With Nomad

[Nomad](https://developer.hashicorp.com/nomad) runs containers on one or more servers. [`litefunc.nomad.hcl`](../litefunc.nomad.hcl) is an example job that does what `compose.yaml` does with Docker. The job has two tasks, `litefunc` for the engine and `console`. The server name, image, data folder, address and memory are examples: replace them with your own.

1. On the server, create the data folder and, inside it, `engines`, the only folder the engine writes to. They must belong to user 1000, which the containers run as.

   ```bash
   sudo install -d -o 1000 -g 1000 /srv/litefunc/data /srv/litefunc/data/engines
   ```

   If you already have a LiteFunc installation with its `data/` folder, copy its content there and make user 1000 the owner. Stop the old one first: a copy made while it is running can be incomplete, and if both are running every schedule starts twice. From its folder, if it is on the same server:

   ```bash
   docker compose stop
   sudo cp -a data/. /srv/litefunc/data/
   sudo chown -R 1000:1000 /srv/litefunc/data
   ```

2. Add these lines to the configuration of the Nomad client on that server, then restart Nomad. If the `client` and `plugin "docker"` blocks already exist, add the lines inside them.

   ```hcl
   client {
     host_network "local" {
       cidr = "127.0.0.1/32"
     }
   }

   plugin "docker" {
     config {
       volumes {
         enabled = true
       }
     }
   }
   ```

   `host_network` gives the name `local` to the address 127.0.0.1, which the job uses for its ports. `volumes` allows jobs to use folders on the server: it applies to every job, not just this one.

3. Choose the image, in the `image` variable at the top of the file: it applies to both tasks. The prebuilt one is `ghcr.io/giangi74/litefunc`, for Intel, AMD and ARM processors: Nomad downloads it for you. After the colon, write the number of a [published version](https://github.com/giangi74/litefunc/pkgs/container/litefunc), not `latest`: Nomad would download it again at every start, and the version could change without your asking.

   If you changed the code or the `Dockerfile`, build the image yourself on the server, with an exact tag, for example the date, and write that one in the variable. `--pull` downloads the latest base images, even if the server already has old ones.

   ```bash
   docker build --pull --target service -t litefunc:2026-12-29 .
   ```

   The image must be built for the server's processor. To build it for an Intel or AMD server on a Mac with an Apple processor, add `--platform linux/amd64`, and then copy it:

   ```bash
   docker build --pull --platform linux/amd64 --target service -t litefunc:2026-12-29 .
   docker save litefunc:2026-12-29 | ssh server docker load
   ```

   Nomad deletes an image a few minutes after the job has stopped, and could not download again one that you built yourself. So add `gc { image = false }` next to `volumes`, in the configuration from step 2. It applies to every job: old images, from any job, stay on the server until you delete them by hand.

4. Put your values in `litefunc.nomad.hcl` and start it with `nomad job run litefunc.nomad.hcl`.
5. Create a token with `nomad alloc exec -task console -job litefunc litefunc token create laptop`, and use it to log in to the console. Until you have a proxy, you can reach it from another computer with `ssh -L 8081:localhost:8081 server`, then open <http://localhost:8081/console>. Also check that the Monitor says **Active**.

Use these commands instead of the Docker ones in the README, in these pages and in the guide:

| With Docker | With Nomad |
| --- | --- |
| `docker compose exec console litefunc …` | `nomad alloc exec -task console -job litefunc litefunc …` |
| `docker compose logs litefunc`, for the engine | `nomad alloc logs -stderr -task litefunc -job litefunc` |
| `docker compose logs console` | `nomad alloc logs -stderr -task console -job litefunc` |
| `docker compose up -d --wait --force-recreate`, to restart | `nomad job restart -yes litefunc` |
| `docker compose stop` | `nomad job stop litefunc`, then wait as explained below |
| `docker compose start`, `docker compose up -d --wait` | `nomad job start litefunc` |

The data is in `/srv/litefunc/data`, or in the folder you chose, instead of `data/`. The functions' libraries are in `alloc/data`, a folder that Nomad creates for the job on the server's disk. An update or a restart on the same server leaves them where they are. After `nomad job stop`, or on another server, they are reinstalled automatically on the first call to each function, which will be slower and needs Internet access.

**Stopping it**, for example to make or restore a backup. `nomad job stop` returns before the containers have ended: LiteFunc has stopped when `nomad job status litefunc`, under **Allocations**, says `complete`. This can take a few seconds, and `dead (stopped)`, which appears immediately, is not enough. If `nomad job start` can no longer find the job, use `nomad job run litefunc.nomad.hcl`.

**Restarting it**, for example after changing a server setting. You need `nomad job restart`: `nomad job run` on an unchanged job does not restart anything.

**Updating it.** Make a backup, write the number of the new version in the `image` variable and run `nomad job run litefunc.nomad.hcl`: the old one stops, then the new one starts. If you build the image yourself, give it a new tag every time; the previous one stays on the server: delete it with `docker rmi` when you no longer need it.

If you change the job, leave these settings as they are:

- **A single copy**, `count = 1`, and no `canary`. Data and logs are files: with two copies running at the same time, every schedule would start twice. This way, an update stops the old one before starting the new one. If a second one starts anyway with that data folder, its engine stops and says that there is already another one.
- **Always the same server**, the one with the data folder: this is what `constraint` is for. If several servers share the folder and you remove `constraint`, add these lines to the `group`: a server that becomes isolated stops its copy before Nomad starts another one elsewhere. Keep the servers' clocks synchronized. However, LiteFunc also stops if the Nomad servers do not respond for 2 minutes, and starts again when they are back.

  ```hcl
  disconnect {
    stop_on_client_after = "2m"
  }
  ```

- **`restart`**, with `mode = "delay"`: Nomad automatically restarts the program that stopped. With its default policy, after a few attempts it would stop the other one too.
- **`service` inside its `task`**, with `check_restart`: a program that is running but no longer responding is restarted after about 30 seconds, while the other one keeps running. With the services in the `group`, a stuck console would restart the engine too.
- **`/data:ro`** in the engine: it only reads the data, and writes to `engines`.
- **Ports only on a local address.** From outside, you go through a proxy with HTTPS on the same server, as in [From another computer](proxy.md).
- **`security_opt`, `cap_drop` and `user`**, the same as in `compose.yaml`: without the three entries of `security_opt` the functions are not isolated.
- **`init`**: without it, finished processes pile up with every call.
- **`kill_timeout`** longer than the 5 seconds that LiteFunc gives calls in progress.
- **`memory`** is for each program, functions included. For the engine, it must be enough for the functions that run at the same time: 4 by default, each with 512 MB if you have not changed its settings. For the console, it must be enough for the test runs, at most two at a time. If the server does not have that much free memory the job does not start, and Nomad says `Dimension "memory" exhausted`.
