variable "target_node_id" {
  type = string
}

variable "target_node_pool" {
  type    = string
  default = "all"
}

variable "target_region" {
  type    = string
  default = "global"
}

variable "target_datacenter" {
  type    = string
  default = "dc1"
}

variable "target_namespace" {
  type    = string
  default = "default"
}

job "workload-identity-consumer-all" {
  region      = var.target_region
  datacenters = [var.target_datacenter]
  namespace   = var.target_namespace
  node_pool   = var.target_node_pool
  type        = "service"

  group "service" {
    count = 1

    constraint {
      attribute = "${node.unique.id}"
      operator  = "="
      value     = var.target_node_id
    }

    task "consumer" {
      driver = "exec"

      config {
        command = "/bin/sh"
        args    = ["-c", "while true; do sleep 300; done"]
      }

      identity {
        name        = "example-all-variable-access"
        aud         = ["nomadproject.io"]
        ttl         = "1h"
        file        = true
        filepath    = "secrets/example-all-variable-access.jwt"
        change_mode = "noop"
      }

      resources {
        cpu    = 25
        memory = 32
      }
    }
  }
}
