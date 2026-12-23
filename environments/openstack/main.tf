# Images can allow SSH password logins, and many clouds' default security
# group admits all ingress. This group admits only SSH from ssh_source_ranges;
# Neutron gives a new group its default allow-all egress rules.
resource "openstack_networking_secgroup_v2" "ssh" {
  name        = local.security_group_name
  description = "dib7-deploy: SSH to ${local.effective_instance_name} from ssh_source_ranges"
}

resource "openstack_networking_secgroup_rule_v2" "ssh" {
  for_each          = toset(var.ssh_source_ranges)
  security_group_id = openstack_networking_secgroup_v2.ssh.id
  description       = "dib7-deploy: SSH from ${each.value}"
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  port_range_min    = 22
  port_range_max    = 22
  remote_ip_prefix  = each.value
}

resource "openstack_compute_instance_v2" "image" {
  name              = local.effective_instance_name
  image_id          = var.image_artifact_id
  flavor_name       = var.flavor_name
  key_pair          = local.effective_key_pair
  security_groups   = distinct(concat([openstack_networking_secgroup_v2.ssh.name], var.security_groups))
  availability_zone = var.availability_zone
  metadata = merge(var.metadata, {
    dib7_image_name    = var.image_logical_name
    dib7_image_version = var.image_version
  })

  network {
    name = local.network_name
    uuid = local.network_id
  }

  # Never boot before the rules that admit SSH exist.
  depends_on = [openstack_networking_secgroup_rule_v2.ssh]

  lifecycle {
    precondition {
      condition     = (local.network_name != null) != (local.network_id != null)
      error_message = "Set exactly one of network_name or network_id in the OpenStack launch settings."
    }

    precondition {
      condition = (
        var.target_region == null ||
        var.image_region == var.target_region
      )
      error_message = "The selected Vault region does not match the region recorded in the image catalog."
    }
  }
}

# dib7 republishes by deleting the image by name and uploading a new one,
# so an older tfvars file can name a UUID that no longer exists. The compute
# instance does not validate image_id until apply; this reports it during plan.
# It is a check rather than a precondition so an instance whose image was
# already replaced can still be planned and destroyed. Glance names images
# after the catalog logical name, and the provider cannot filter by ID.
check "catalog_image_available" {
  data "openstack_images_image_ids_v2" "catalog" {
    name   = var.image_logical_name
    region = var.image_region
  }

  assert {
    condition     = contains(data.openstack_images_image_ids_v2.catalog.ids, var.image_artifact_id)
    error_message = "Glance image ${var.image_artifact_id} (${var.image_logical_name} catalog version ${var.image_version}) is not available to this project; dib7 may have republished it. Regenerate the tfvars from the current catalog before creating or replacing the instance."
  }
}
