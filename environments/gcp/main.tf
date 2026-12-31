resource "terraform_data" "image_revision" {
  triggers_replace = {
    logical_name = var.image_logical_name
    artifact_id  = var.image_artifact_id
    version      = var.image_version
  }
}

data "google_compute_subnetwork" "selected" {
  count     = var.network == null && var.subnetwork != null ? 1 : 0
  project   = var.project_id
  region    = local.region
  self_link = startswith(var.subnetwork, "https://") ? var.subnetwork : null
  name      = startswith(var.subnetwork, "https://") ? null : var.subnetwork
}

# Images can allow SSH password logins, and the default VPC's default-allow-ssh
# admits the whole internet. These two rules target only this instance's tag:
# SSH from ssh_source_ranges is allowed at priority 900, and all other ingress
# is denied at priority 1000, ahead of the default rules at 65534. A rule that
# should admit more traffic to this instance needs a priority below 1000.
resource "google_compute_firewall" "allow_ssh" {
  name          = "${local.firewall_id}-allow-ssh"
  project       = var.project_id
  network       = local.firewall_network
  description   = "dib7-deploy: SSH to ${local.effective_instance_name} in ${var.zone} from ssh_source_ranges"
  direction     = "INGRESS"
  priority      = 900
  source_ranges = var.ssh_source_ranges
  target_tags   = [local.firewall_id]

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }

  lifecycle {
    precondition {
      condition     = local.firewall_network != null
      error_message = "Set network or subnetwork; the firewall rules need the instance's VPC network."
    }
  }
}

resource "google_compute_firewall" "deny_ingress" {
  name          = "${local.firewall_id}-deny-ingress"
  project       = var.project_id
  network       = local.firewall_network
  description   = "dib7-deploy: deny all other ingress to ${local.effective_instance_name} in ${var.zone}"
  direction     = "INGRESS"
  priority      = 1000
  source_ranges = ["0.0.0.0/0"]
  target_tags   = [local.firewall_id]

  deny {
    protocol = "all"
  }

  lifecycle {
    precondition {
      condition     = local.firewall_network != null
      error_message = "Set network or subnetwork; the firewall rules need the instance's VPC network."
    }
  }
}

resource "google_compute_instance" "image" {
  name                      = local.effective_instance_name
  project                   = var.project_id
  zone                      = var.zone
  machine_type              = var.machine_type
  tags                      = distinct(concat(var.network_tags, [local.firewall_id]))
  metadata                  = merge(var.metadata, local.ssh_metadata)
  allow_stopping_for_update = var.allow_stopping_for_update

  labels = merge(var.labels, {
    # Label values allow only lowercase letters, digits, underscore and hyphen.
    dib7_image_name = replace(lower(var.image_logical_name), "/[^a-z0-9_-]/", "-")
    dib7_image_run  = replace(lower(var.image_version), "/[^a-z0-9_-]/", "-")
  })

  boot_disk {
    auto_delete = true

    initialize_params {
      image = var.image_artifact_id
      size  = var.boot_disk_size_gb
      type  = var.boot_disk_type
    }
  }

  network_interface {
    network    = var.network
    subnetwork = var.subnetwork

    dynamic "access_config" {
      for_each = var.assign_public_ip ? [true] : []
      content {}
    }
  }

  dynamic "service_account" {
    for_each = var.service_account_email == null ? [] : [var.service_account_email]
    content {
      email  = service_account.value
      scopes = var.service_account_scopes
    }
  }

  # Never boot before the rules that restrict it exist.
  depends_on = [
    google_compute_firewall.allow_ssh,
    google_compute_firewall.deny_ingress,
  ]

  lifecycle {
    replace_triggered_by = [terraform_data.image_revision]

    precondition {
      condition     = var.network != null || var.subnetwork != null
      error_message = "Set network or subnetwork; a Compute Engine instance needs a VPC attachment."
    }

    precondition {
      condition     = var.ssh_public_key == null || (var.image_ssh_username != null && length(trimspace(var.image_ssh_username)) > 0)
      error_message = "A public key was provided, but the catalog has no image_ssh_username for this image."
    }

    precondition {
      condition     = var.ssh_public_key == null || !contains(keys(var.metadata), "ssh-keys")
      error_message = "Set either ssh_public_key or metadata[\"ssh-keys\"], not both."
    }
  }
}
