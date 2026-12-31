# Catalog to tfvars generators

Each provider script selects the latest `published` catalog row for a logical
image and writes a tfvars file under the private top-level `inventory/`
directory. When several published rows match, every provider selects the
newest numeric (epoch) `version` in the selected catalog scope; it fails if
any of those rows has a non-numeric version or the latest version is duplicated.
AWS commonly has several versions per image, while Azure, GCP, OpenStack, and
vSphere normally have one current row per image and scope. All providers fail if
multiple projects, regions, or scopes match until selectors are supplied. The selector values below are shell variables that
you set for the catalog owner/location. The generators require explicit
`--project` values where shown; they do not read the wrapper's `DIB7_*`
selectors. Catalog owner/project can differ from the deployment target.

```bash
: "${AWS_TARGET_PROJECT:?Set the target AWS account ID}"
: "${AZURE_CATALOG_PROJECT:?Set the Azure subscription that holds the image}"
: "${GCP_TARGET_PROJECT:?Set the GCP deployment project ID}"
: "${OS_CATALOG_PROJECT:?Set the OpenStack catalog owner project}"
python3 bin/generate-aws-tfvars.py ubuntu26041-base --region us-west-2 --project "${AWS_CATALOG_PROJECT:-$AWS_TARGET_PROJECT}"
python3 bin/generate-azure-tfvars.py ubuntu26041-base --project "${AZURE_CATALOG_PROJECT}"
python3 bin/generate-gcp-tfvars.py ubuntu26041-base --project "${GCP_CATALOG_PROJECT:-$GCP_TARGET_PROJECT}"
python3 bin/generate-openstack-tfvars.py ubuntu26041-base --region US-WEST-OR-1 --project "${OS_CATALOG_PROJECT}"
python3 bin/generate-vsphere-tfvars.py ubuntu26041-base --scope vcenter=legacy --scope content_library=Content_Library
```

Generators and wrappers use `$DIB7_CATALOG_DIR/image-catalog.json` when
`DIB7_CATALOG_DIR` is set. Otherwise they use
`$ARTIFACT_ROOT/catalogs/image-catalog.json` (`ARTIFACT_ROOT` defaults to
`/work/dib7`). If that file is missing, they fall back to
`catalogs/image-catalog.json` in the sibling dib7 checkout when it exists.
To use a different snapshot for generation and drift checks, set
`DIB7_CATALOG_DIR` for both commands. The generators also accept
`--catalog PATH` for a one-time input file and `--output PATH` for a
different destination. The default filename includes the selected project and non-location
scope, but omits region and zone for a consistent naming convention across
providers. All non-location scope values use the same `key-value` filename
format, including vSphere's vCenter and content-library scope. If the default
file already describes a different target or its target is unreadable, use
`--output` to choose a destination.

All generators emit the same catalog-derived variable names: `image_logical_name`,
`image_artifact_id`, `image_artifact_type`, `image_version`,
`image_architecture`, `image_boot_mode`, `image_ssh_username`, `image_project`,
`image_region`, and `image_scope`. The image's SSH username comes from the
catalog; account-specific networking remains in launch settings. AWS defaults
the EC2 key pair name to the SSH username when no explicit `key_name` is given.
OpenStack defaults the Nova key pair name to the catalog SSH username unless
`key_pair` is set explicitly.

After editing the encrypted provider files in dib7's vault directory,
mirror them into HashiCorp Vault with `bin/sync-ansible-vault-to-hashicorp.py`.
See the [Vault sync guide](../doc/vault-sync.md) for source lookup and setup.

The Terraform roots currently include AWS, Azure, GCP, OpenStack, and vSphere.
Run them with `bin/terraform-aws.py`, `bin/terraform-azure.py`,
`bin/terraform-gcp.py`, `bin/terraform-openstack.py`, and
`bin/terraform-vsphere.py`; these wrappers read provider credentials from
HashiCorp Vault KV v2. See the provider environment READMEs and `doc/vault-aws.md`,
`doc/vault-azure.md`, `doc/vault-gcp.md`, `doc/vault-openstack.md`, and
`doc/vault-vsphere.md` for launch inputs and Vault setup.

## Catalog checks

Before `plan` or `apply`, the wrappers compare generated tfvars files with the
current dib7 catalog. This covers `-var-file` on the command line or in
`TF_CLI_ARGS` or `TF_CLI_ARGS_<command>`, and generated `terraform.tfvars`
and `*.auto.tfvars` files. For `apply PLAN`, the wrapper checks the image
variables recorded in the saved plan. For a fresh plan, supply image inputs
through generated tfvars and keep image overrides out of launch settings and
`-var` flags so Terraform uses the values the wrapper checked. If strict mode
finds no generated tfvars for a fresh plan, the wrapper warns and lets
Terraform continue.

dib7 republishes GCP, Azure, OpenStack, and vSphere images in place and
keeps only the latest catalog row. An older file can name a deleted OpenStack
image or label new content with the previous version. Review the Terraform
plan after regenerating. Azure, GCP, and vSphere replace the instance when
`image_version` changes. An AWS AMI ID or OpenStack image ID change also
replaces the instance.

For GCP, Azure, OpenStack, and vSphere, drift or an unreadable catalog stops the
run, as does a saved plan whose image inputs cannot be read. Published rows
with ambiguous versions and changes to architecture, boot mode, or SSH username
also trigger the check. Destroy-only operations, including saved destroy plans,
skip it so an image that was removed from the catalog does not block teardown.
Regenerate the tfvars and save a new plan if the saved plan is stale. For AWS these checks
only warn so operators can deploy older AMIs that are still available.
Set `DIB7_STRICT_CATALOG=1` to stop on catalog check failures or
`DIB7_STRICT_CATALOG=0` to treat them as warnings.

Use `python3 bin/backup-terraform-state.py DESTINATION` to copy state snapshots
to a mounted backup disk or secured share outside the repository. See
`doc/state-management.md` for backup and workspace details.
