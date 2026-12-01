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

The default catalog is the one dib7 publishes:
`$DIB7_CATALOG_DIR/image-catalog.json` when that is set, else
`$ARTIFACT_ROOT/catalogs/image-catalog.json` (default `/work/dib7`), else
`../dib7/catalogs/image-catalog.json` until the catalog has been moved out
of the checkout. `bin/dib7_paths.py` holds this rule, the same one dib7
uses. Pass `--catalog PATH` when consuming another
catalog snapshot. Use `--output PATH` to choose a different destination. By
default the output filename includes the selected project and non-location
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

The canonical provider settings and credentials remain in the encrypted
files in dib7's vault directory (`$ARTIFACT_ROOT/vaults`, or the
dib7 checkout's `vaults/` until they are moved). Mirror those files into HashiCorp Vault after
updating them with `bin/sync-ansible-vault-to-hashicorp.py`; see
`doc/vault-sync.md`.

The Terraform roots currently include AWS, Azure, GCP, OpenStack, and vSphere.
Run them with `bin/terraform-aws.py`, `bin/terraform-azure.py`,
`bin/terraform-gcp.py`, `bin/terraform-openstack.py`, and
`bin/terraform-vsphere.py`; these wrappers fetch provider credentials from
Vault. See the provider environment READMEs and `doc/vault-aws.md`,
`doc/vault-azure.md`, `doc/vault-gcp.md`, `doc/vault-openstack.md`, and
`doc/vault-vsphere.md` for launch inputs and Vault setup.

Before `plan` or `apply`, the wrappers compare generated tfvars files with the
current dib7 catalog. This covers `-var-file` on the command line or in
`TF_CLI_ARGS` or `TF_CLI_ARGS_<command>`, and generated `terraform.tfvars`
and `*.auto.tfvars` files. For `apply PLAN`, the wrapper checks the image
variables recorded in the saved plan. For a fresh plan, use generated tfvars
for all image inputs to keep them covered by the check. dib7 republishes GCP, Azure, OpenStack,
and vSphere images in place under the same name and keeps only the latest
catalog row, so an older file can name a deleted OpenStack image or label new
image content with an old version. Regenerate the file before creating or
replacing instances. Regenerating changes `image_version`, which replaces
instances deployed from the older version.

For GCP, Azure, OpenStack, and vSphere, drift or an unreadable catalog stops the
run, as does a saved plan whose image inputs cannot be read. Regenerate and
save a new plan if the saved plan is stale. For AWS these checks only warn,
because older AMIs stay deployable and deploying one
on purpose is legitimate. `DIB7_STRICT_CATALOG` overrides this for every
provider: `1` always stops, `0` only warns.

Use `python3 bin/backup-terraform-state.py DESTINATION` to copy state snapshots
to a mounted backup disk or secured share outside the repository. See
`doc/state-management.md` for backup and workspace details.
