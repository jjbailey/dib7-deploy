# Allow one trusted operator to sync and read dib7's provider data.
path "secret/data/dib7-deploy/aws" {
  capabilities = ["create", "read", "update"]
}

path "secret/data/dib7-deploy/azure" {
  capabilities = ["create", "read", "update"]
}

path "secret/data/dib7-deploy/gcp" {
  capabilities = ["create", "read", "update"]
}

path "secret/data/dib7-deploy/openstack" {
  capabilities = ["create", "read", "update"]
}

path "secret/data/dib7-deploy/vsphere" {
  capabilities = ["create", "read", "update"]
}
