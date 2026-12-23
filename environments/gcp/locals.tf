locals {
  effective_instance_name = var.instance_name == null ? var.image_logical_name : var.instance_name
  region                  = regex("^(.+)-[a-z]$", var.zone)[0]

  # Network tag and rule-name prefix for this deployment's firewall rules. The
  # hash keeps two deployments of one instance name in different zones apart.
  firewall_id = "dib7-${substr(sha1("${var.project_id}/${var.zone}/${local.effective_instance_name}"), 0, 10)}"

  # Firewall rules attach to a network, so a subnetwork-only layout looks up
  # the subnetwork's network.
  firewall_network = var.network != null ? var.network : try(data.google_compute_subnetwork.selected[0].network, null)
  ssh_metadata = var.ssh_public_key == null || var.image_ssh_username == null ? {} : {
    "ssh-keys" = "${var.image_ssh_username}:${trimspace(var.ssh_public_key)}"
  }
}
