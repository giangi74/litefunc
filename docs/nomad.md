[LiteFunc](../README.md) · [Italiano](nomad.it.md)

# With Nomad

[Nomad](https://developer.hashicorp.com/nomad) starts containers on one or more servers. [`litefunc.nomad.hcl`](../litefunc.nomad.hcl) is an example job, which does what `compose.yaml` does with Docker. The job has two tasks, `litefunc` for the engine and `console`. The name of the server, the image, the folder of the data, the address and the memory are examples: put your own.

1. On the server create the folder of the data and, inside it, `engines`, the only one the engine writes in. They must belong to user 1000, the one the containers run as.

   ```bash
   sudo install -d -o 1000 -g 1000 /srv/litefunc/data /srv/litefunc/data/engines
   ```

   If you already have a LiteFunc with its `data/` folder, copy its content there and give it to user 1000. But first stop the old one: a copy made while it runs can be half written, and with both running every schedule starts twice. From its folder, if it is on the same server:

   ```bash
   docker compose stop
   sudo cp -a data/. /srv/litefunc/data/
   sudo chown -R 1000:1000 /srv/litefunc/data
   ```

2. Add these lines to the configuration of the Nomad client on that server, then restart Nomad. If the blocks `client` and `plugin "docker"` are already there, put the lines inside them.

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

   `host_network` gives the name `local` to the address 127.0.0.1, which the job uses for the ports. `volumes` lets the jobs use folders of the server: it applies to every job, not only to this one.

3. Choose the image, in `image`, the same for the two tasks. The ready-made one is `ghcr.io/giangi74/litefunc`, for Intel, AMD and ARM processors: Nomad downloads it by itself. After the colon write the number of a [published version](https://github.com/giangi74/litefunc/pkgs/container/litefunc), not `latest`: Nomad would download it again at every start, and the version could change without you asking.

   If you changed the code or the `Dockerfile`, build it yourself on the server, with an exact tag, for example the date, and write that one in `image`. `--pull` takes the latest images to start from, even if the server already has old ones.

   ```bash
   docker build --pull --target service -t litefunc:2026-12-29 .
   ```

   The image must be made for the processor of the server. From a Mac with an Apple processor, for an Intel or AMD server, add `--platform linux/amd64`, and then copy it:

   ```bash
   docker build --pull --platform linux/amd64 --target service -t litefunc:2026-12-29 .
   docker save litefunc:2026-12-29 | ssh server docker load
   ```

   Nomad deletes an image a few minutes after the job has stopped, and would not find again one that you built. So add `gc { image = false }` next to `volumes`, in the configuration of step 2. It applies to every job: the old images, of any job, stay on the server until you delete them by hand.

4. Put your values in `litefunc.nomad.hcl` and start it with `nomad job run litefunc.nomad.hcl`.
5. Create a token with `nomad alloc exec -task console -job litefunc litefunc token create laptop`, and log in to the console with it. Until you have a proxy, from another computer you get there with `ssh -L 8081:localhost:8081 server`, then open <http://localhost:8081/console>. Check also that the Monitor says **Active**.

In place of the Docker commands that you find in the README, in these pages and in the guide:

| With Docker | With Nomad |
| --- | --- |
| `docker compose exec console litefunc …` | `nomad alloc exec -task console -job litefunc litefunc …` |
| `docker compose logs litefunc`, for the engine | `nomad alloc logs -stderr -task litefunc -job litefunc` |
| `docker compose logs console` | `nomad alloc logs -stderr -task console -job litefunc` |
| `docker compose up -d --wait --force-recreate`, to restart | `nomad job restart -yes litefunc` |
| `docker compose stop` | `nomad job stop litefunc`, then wait as explained below |
| `docker compose start`, `docker compose up -d --wait` | `nomad job start litefunc` |

The data is in `/srv/litefunc/data`, or in the folder you chose, instead of `data/`. The libraries of the functions are in `alloc/data`, a folder that Nomad makes for the job on the disk of the server. An update or a restart on the same server leaves them where they are. After `nomad job stop`, or on another server, they are installed again by themselves at the first call of each function, which will be slower and needs the Internet.

**Stopping it**, for example for a backup or to restore one. `nomad job stop` comes back before the containers have ended: LiteFunc has stopped when `nomad job status litefunc`, under **Allocations**, says `complete`. It can take some seconds, and `dead (stopped)`, which appears at once, is not enough. If `nomad job start` then no longer finds the job, use `nomad job run litefunc.nomad.hcl`.

**Restarting it**, for example after changing a setting of the server. You need `nomad job restart`: `nomad job run` on a job that has not changed restarts nothing.

**Updating it.** Make a backup, write the number of the new version in the two `image` lines and run `nomad job run litefunc.nomad.hcl`: the old one stops, then the new one starts. If you build the image yourself, give it a new tag every time; the earlier one stays on the server: delete it with `docker rmi` when you no longer need it.

If you change the job, leave these things as they are:

- **A single copy**, `count = 1`, and no `canary`. Data and log are files: with two copies together every schedule would start twice. This way an update stops the old one before starting the new one. If a second one starts anyway with that data folder, its engine stops and says that there is already another one.
- **Always the same server**, the one with the folder of the data: `constraint` says so. If instead several servers share the folder and you remove `constraint`, add these lines to the `group`: a server left isolated stops its copy before Nomad starts another one elsewhere. Keep the clocks of the servers aligned. LiteFunc also stops, though, if the servers of Nomad do not answer for 2 minutes, and starts again when they are back.

  ```hcl
  disconnect {
    stop_on_client_after = "2m"
  }
  ```

- **`restart`**, with `mode = "delay"`: Nomad starts again by itself the program that stopped. With its usual rule, after a few attempts it would stop the other one too.
- **`service` inside its `task`**, with `check_restart`: a program that is running but no longer answers is started again after about 30 seconds, and the other one goes on. With the services in the `group`, a stuck console would make the engine start again too.
- **`/data:ro`** in the engine: it only reads the data, and writes in `engines`.
- **The ports only on a local address.** From outside you go through a proxy with HTTPS on the same server, as in [From another computer](proxy.md).
- **`security_opt`, `cap_drop` and `user`**, the same as in `compose.yaml`: without the three entries of `security_opt` the functions are not isolated.
- **`init`**: without it, the processes that ended pile up at every call.
- **`kill_timeout`** longer than the 5 seconds that LiteFunc gives to the calls in progress.
- **`memory`** is for each program, functions included. For the engine it must be enough for those that run together: at first they are 4, each with 512 MB if you have not changed its settings. For the console, for the trials, at most two together. If the server does not have all that memory free the job does not start, and Nomad says `Dimension "memory" exhausted`.
