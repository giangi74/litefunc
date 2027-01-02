# Example job for Nomad: it does what compose.yaml does with Docker. The steps are in docs/nomad.md.
# Examples to change: the name of the server, the image, the folder of the data, the address of the port and the memory.

# The image, for the engine and the console. An exact tag: with latest, Nomad would try to download it every time
variable "image" {
  type    = string
  default = "ghcr.io/giangi74/litefunc:0.30.0"
}

job "litefunc" {
  group "litefunc" {
    # never two copies together, so no canary either: every schedule would start twice
    count = 1

    # The engine and the console are two programs. One that stops is started again, for ever: with the usual rule, after a few
    # times Nomad would stop the other one too
    restart {
      attempts = 3
      delay    = "5s"
      interval = "1m"
      mode     = "delay"
    }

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
      port "console" {
        static       = 8081
        to           = 8081
        host_network = "local"
      }
    }

    # the engine: it answers the calls and starts the schedules, whatever the console does
    task "litefunc" {
      driver = "docker"
      # the owner of the folder of the data
      user = "1000:1000"
      # LiteFunc gives 5 seconds to the calls in progress
      kill_timeout = "15s"
      # Nomad takes the address off its list of services, and a second later stops the program. Without it, a warning at every run
      shutdown_delay = "1s"

      # in its task and not in the group: there, when one program does not answer, Nomad would start both again
      service {
        name     = "litefunc"
        provider = "nomad"
        port     = "http"

        check {
          type     = "http"
          path     = "/health"
          interval = "10s"
          timeout  = "3s"

          # it is running but does not answer: after about 30 seconds it is started again
          check_restart {
            limit = 3
            grace = "60s"
          }
        }
      }

      config {
        image = var.image
        ports = ["http"]
        # The folder of the server comes before the colon. The engine only reads the data, and writes in its own folder: engines
        # must be there before the first start
        volumes = ["/srv/litefunc/data:/data:ro", "/srv/litefunc/data/engines:/data/engines"]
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
        # MB, for the engine and all the functions that run together: at first 4, of 512 MB each
        memory = 2560
      }
    }

    task "console" {
      driver = "docker"
      user   = "1000:1000"
      # as for the engine
      shutdown_delay = "1s"

      service {
        name     = "litefunc-console"
        provider = "nomad"
        port     = "console"

        check {
          type     = "http"
          path     = "/health"
          interval = "10s"
          timeout  = "3s"

          check_restart {
            limit = 3
            grace = "60s"
          }
        }
      }

      config {
        image        = var.image
        command      = "litefunc"
        args         = ["console"]
        ports        = ["console"]
        volumes      = ["/srv/litefunc/data:/data"]
        init         = true
        cap_drop     = ["ALL"]
        security_opt = ["no-new-privileges:true", "seccomp=unconfined", "apparmor=unconfined"]
      }

      env {
        LITEFUNC_ENVIRONMENTS = "${NOMAD_ALLOC_DIR}/data"
      }

      resources {
        cpu = 500
        # MB, for the console and the trials that run together: two, of 512 MB each
        memory = 1536
      }
    }
  }
}
