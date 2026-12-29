terraform {
  # 1.9 lets a variable validation refer to other variables.
  required_version = ">= 1.9.0"

  required_providers {
    openstack = {
      source  = "terraform-provider-openstack/openstack"
      version = "~> 3.0"
    }
  }

  backend "local" {
    path          = "../../inventory/openstack/terraform.tfstate"
    workspace_dir = "../../inventory/openstack/terraform.tfstate.d"
  }
}
