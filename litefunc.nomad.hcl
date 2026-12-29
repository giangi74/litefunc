# Example job for Nomad: it does what compose.yaml does with Docker. The steps are in the README, under "With Nomad".
# Examples to change: the name of the server, the image, the folder of the data, the address of the port and the memory.
job "litefunc" {
  group "litefunc" {
    # never two copies together, so no canary either: every schedule would start twice
    count = 1

    # Nomad takes the address off its list of services, and a second later stops LiteFunc. Without it, a warning at every run
    shutdown_delay = "1s"

    # always the server that has the folder of the data
    constraint {
      attribute = "${attr.unique.hostname}"
      value     = "server"
    }

    # an update on the same server keeps alloc/data, where the libraries are; elsewhere they are installed again
    ephemeral_disk {
      sticky = true
    }

    network {
      port "http" {
        static = 8080
        to     = 8080
        # 127.0.0.1, named in the configuration of the Nomad client: from outside, through a proxy with HTTPS
        host_network = "local"
      }
    }

    service {
      name     = "litefunc"
      provider = "nomad"
      port     = "http"

      check {
        type     = "http"
        path     = "/health"
        interval = "10s"
        timeout  = "3s"
      }
    }

    task "litefunc" {
      driver = "docker"
      # the owner of the folder of the data
      user = "1000:1000"
      # LiteFunc gives 5 seconds to the calls in progress
      kill_timeout = "15s"

      config {
        # an exact tag: with latest, Nomad would try to download it every time
        image = "ghcr.io/giangi74/litefunc:0.10.0"
        ports = ["http"]
        # the folder of the server comes before the colon
        volumes = ["/srv/litefunc/data:/data"]
        # without it, the processes that ended pile up
        init     = true
        cap_drop = ["ALL"]
        # bubblewrap needs what Docker's seccomp and AppArmor forbid: LiteFunc applies the seccomp filter by itself, as it starts
        security_opt = ["no-new-privileges:true", "seccomp=unconfined", "apparmor=unconfined"]
      }

      env {
        # the libraries: a folder that Nomad makes for the job, on the disk of the server
        LITEFUNC_ENVIRONMENTS = "${NOMAD_ALLOC_DIR}/data"
      }

      resources {
        cpu = 1000
        # MB, for LiteFunc and all the functions that run together: at first 4, of 512 MB each
        memory = 3072
      }
    }
  }
}
