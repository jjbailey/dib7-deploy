data "vsphere_datacenter" "target" {
  name = var.datacenter
}

data "vsphere_virtual_machine" "image_template" {
  count         = var.destroy_without_template ? 0 : 1
  name          = var.image_artifact_id
  datacenter_id = data.vsphere_datacenter.target.id
  folder        = var.template_folder

  lifecycle {
    precondition {
      condition = (
        var.target_vcenter_key == null ||
        lookup(var.image_scope, "vcenter", null) == var.target_vcenter_key
      )
      error_message = "The selected HashiCorp Vault vCenter does not match the vCenter recorded in the image catalog scope."
    }
  }
}

data "vsphere_resource_pool" "target" {
  count         = var.resource_pool != null && trimspace(var.resource_pool) != "" ? 1 : 0
  name          = var.resource_pool
  datacenter_id = data.vsphere_datacenter.target.id
}

data "vsphere_host" "compute" {
  count         = var.resource_pool == null || trimspace(var.resource_pool) == "" ? 1 : 0
  name          = var.compute_host != null && trimspace(var.compute_host) != "" ? var.compute_host : null
  datacenter_id = data.vsphere_datacenter.target.id
}

data "vsphere_datastore" "target" {
  name          = var.datastore
  datacenter_id = data.vsphere_datacenter.target.id
}

data "vsphere_network" "target" {
  name          = var.network
  datacenter_id = data.vsphere_datacenter.target.id
}

resource "terraform_data" "image_revision" {
  triggers_replace = {
    logical_name = var.image_logical_name
    artifact_id  = var.image_artifact_id
    version      = var.image_version
  }
}

resource "vsphere_virtual_machine" "image" {
  name             = local.effective_vm_name
  resource_pool_id = local.effective_resource_pool_id
  datastore_id     = data.vsphere_datastore.target.id
  folder           = var.vm_folder
  num_cpus         = var.num_cpus
  memory           = var.memory_mb
  guest_id         = local.effective_guest_id
  firmware         = local.firmware
  scsi_type        = var.scsi_type
  extra_config     = local.guest_extra_config

  network_interface {
    network_id   = data.vsphere_network.target.id
    adapter_type = "vmxnet3"
  }

  disk {
    label            = "Hard disk 1"
    size             = var.disk_size_gb
    thin_provisioned = var.thin_provisioned
  }

  dynamic "clone" {
    for_each = data.vsphere_virtual_machine.image_template
    content {
      template_uuid = clone.value.id
    }
  }

  lifecycle {
    precondition {
      condition     = !var.destroy_without_template
      error_message = "Skipping the image template lookup is only supported in destroy mode."
    }

    replace_triggered_by = [terraform_data.image_revision]

    # dib7 republishes templates under the same name. The publisher must
    # advance the catalog version so image_revision triggers replacement.
    ignore_changes = [clone[0].template_uuid]
  }
}
