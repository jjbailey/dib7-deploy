# OpenStack Instance Environment

This Terraform root launches one Nova instance from a Glance image selected
from the dib7 catalog. The image UUID, project, and region come from the
catalog; flavor, network, key pair, security groups, and optional availability
zone are local launch settings.

The catalog's project identifies the project that owns the image. The project
used to create a server comes from the selected Vault credentials and may
differ when the image is shared with that project. Accept the shared image
membership in the target project so Terraform can find it during planning.
See the [OpenStack setup guide](../../doc/vault-openstack.md#generate-catalog-variables-and-launch).

## Select a published image

From the repository root, browse published OpenStack entries and generate
tfvars using the image owner's project and catalog region:

```bash
python3 ../dib7/bin/list-image-catalog.py \
  --provider openstack --image ubuntu26041-base
: "${OS_CATALOG_PROJECT:?Set the catalog image owner project}"
: "${OS_CATALOG_REGION:?Set the catalog region from the report}"
python3 bin/generate-openstack-tfvars.py ubuntu26041-base \
  --project "$OS_CATALOG_PROJECT" --region "$OS_CATALOG_REGION"
```

The generator writes
`inventory/openstack/ubuntu26041-base-project-${OS_CATALOG_PROJECT}.tfvars`.
See [`doc/vault-openstack.md`](../../doc/vault-openstack.md) for launch
settings and plan/apply commands.

The OpenStack runner reads authentication from HashiCorp Vault and passes it to
the provider through `OS_*` environment variables. The encrypted
`openstack.yml` in [dib7's vault directory](../../doc/vault-sync.md)
remains the source of truth. See
[`doc/vault-openstack.md`](../../doc/vault-openstack.md) for Vault setup and a
plan example.

Terraform state is local at `inventory/openstack/terraform.tfstate` (default
workspace; named workspaces use
`inventory/openstack/terraform.tfstate.d/<workspace>/terraform.tfstate`) and
ignored by Git. Keep it local and back it up to a secured location outside the
repository.
See [`doc/state-management.md`](../../doc/state-management.md) for named
workspaces and external state backups.

## Updating to a new image

The instance's `image_id` cannot change in place, so applying tfvars
regenerated for a newer image **destroys the running instance and creates a
new one**. Plan first and check for `must be replaced`.

The wrapper stops when generated image tfvars or a saved plan are stale.
Regenerate the tfvars and create a new plan. See the shared
[catalog checks](../../bin/README.md#catalog-checks) for inputs and overrides.
