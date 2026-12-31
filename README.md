# dib7-deploy

Terraform project for launching instances from images published by
[`dib7`](https://github.com/jjbailey/dib7). `dib7` remains responsible for
building QCOW2 images, importing them into supported clouds, and publishing
their artifact identifiers to its image catalog.

This project supports AWS, Azure, GCP, OpenStack, and VMware vSphere. The tfvars
generators read the catalog contract documented in
[`doc/image-catalog.md`](https://github.com/jjbailey/dib7/blob/main/doc/image-catalog.md),
and each provider's Terraform root uses the selected published image to launch
an instance in the corresponding environment.

## Prerequisites

- HashiCorp Terraform 1.9.0 or later (the vSphere and OpenStack roots require `>= 1.9.0`).
- Python 3.10 or later with the dependencies in `requirements.txt` (`boto3`
  for the AWS wrapper, `PyYAML` for the Vault sync script). Create the
  `~/.dib7` environment once, then install the dependencies:

  ```bash
  python3 -m venv ~/.dib7
  ~/.dib7/bin/python -m pip install -r requirements.txt
  ```

- The HashiCorp `vault` CLI, configured as described in
  [`doc/vault-sync.md`](doc/vault-sync.md), and `ansible-vault` for syncing.
  To install a Vault server, by playbook or by hand, see
  [`doc/vault-install.md`](doc/vault-install.md).
- A published image catalog from `dib7` and access to its encrypted
  Ansible Vault provider files if you run the sync command. Both default to locations under
  `ARTIFACT_ROOT` (`/work/dib7`). See the
  [catalog lookup order](bin/README.md) and [Vault source lookup order](doc/vault-sync.md).

## Repository layout

- `bin/` holds the catalog-to-tfvars generators, the Vault-backed Terraform
  wrappers, and the Vault sync and state backup scripts. See
  [`bin/README.md`](bin/README.md).
- `environments/` holds one Terraform root per provider: `aws`, `azure`,
  `gcp`, `openstack`, and `vsphere`.
- `doc/` holds the Vault and state-management guides.
- `playbooks/` holds the Ansible playbook that installs a Vault server.
- `policies/` holds the HashiCorp Vault policies for the wrappers and the sync
  command.
- `inventory/` holds generated or machine-specific deployment data locally.
  Reviewed catalog tfvars and launch settings are tracked in the private
  checkout; Terraform state, backups, plans, and provider caches are not.
  See [`inventory/README.md`](inventory/README.md).
- `tests/` holds the unit tests.

The catalog is the source for published image identifiers. Generated tfvars are
reproducible, but review launch settings before committing them. Keep Terraform
state backed up separately; state can contain sensitive resource attributes.

## Browse and deploy a published image

From the repository root, use the listing tool in a sibling `dib7`
checkout to list all published catalog entries.

```bash
python3 ../dib7/bin/list-image-catalog.py
```

Filter the report to find a logical image in a provider, for example:

```bash
python3 ../dib7/bin/list-image-catalog.py \
  --provider openstack --image ubuntu26041-base
```

Choose the entry whose provider, project, region, and scope match the target
environment. The report includes its version and artifact ID. Each provider's
tfvars generator selects the newest published entry for the image and scope;
review the generated `image_version` and `image_artifact_id` before planning.
The provider READMEs show the catalog lookup and generator command, while the
Vault guides cover credentials, launch settings, and plan/apply commands.

See [`bin/README.md`](bin/README.md) for generator selectors and
[`doc/state-management.md`](doc/state-management.md) for separate Terraform
workspaces.

The launch environments are [AWS](environments/aws/README.md),
[Azure](environments/azure/README.md), [GCP](environments/gcp/README.md), [OpenStack](environments/openstack/README.md),
and [vSphere](environments/vsphere/README.md). Each uses catalog-derived image
fields and keeps destination placement and VM settings in local inventory.
The encrypted Ansible Vault files in `dib7` are the source of truth for
provider credentials and settings. The sync script decrypts them with
`ansible-vault` and copies the data to HashiCorp Vault KV v2. The Terraform
wrappers read the mirrored data at runtime with the HashiCorp `vault` CLI. See [`doc/vault-sync.md`](doc/vault-sync.md),
[`doc/vault-aws.md`](doc/vault-aws.md),
[`doc/vault-azure.md`](doc/vault-azure.md),
[`doc/vault-gcp.md`](doc/vault-gcp.md),
[`doc/vault-openstack.md`](doc/vault-openstack.md), and
[`doc/vault-vsphere.md`](doc/vault-vsphere.md).

## Checks

Run the local gate before committing:

```bash
tests/validate.sh
```

It runs the unit tests, `bash -n` and `shellcheck` on the shell scripts, an
Ansible syntax check when Ansible is installed, `terraform fmt -check`,
and `terraform validate` on a scratch copy of each provider root. It needs no
cloud or Vault access. With Terraform's default installer, each scratch init
contacts the registry and reuses packages in
`~/.cache/dib7-deploy/terraform-plugins`. To validate offline, point
`TF_CLI_CONFIG_FILE` at a Terraform CLI config that uses a populated
filesystem mirror. The existing warm cache can serve as the mirror if it
contains every locked provider for your platform:

```hcl
provider_installation {
  filesystem_mirror {
    path = "/absolute/path/to/populated/provider-mirror"
  }
}
```

If the mirror uses the default cache path, create a separate directory and
point `TF_PLUGIN_CACHE_DIR` at it. Set `SKIP_TERRAFORM_VALIDATE=1` to run
the other checks without initializing Terraform. Run the unit tests on their
own with the following command.

```bash
python3 -m unittest discover -s tests -v
```

See [`doc/state-management.md`](doc/state-management.md) for separate
deployment workspaces and state backups.

Maintenance and support terms are in [`MAINTENANCE-TERMS.md`](MAINTENANCE-TERMS.md).

## License

dib7-deploy: Terraform deployment repo for dib7

Copyright (C) 2026 Jack Bailey

This program is free software: you can redistribute it and/or modify it
under the terms of the GNU General Public License as published by the Free
Software Foundation, either version 3 of the License, or (at your option)
any later version.

This program is distributed in the hope that it will be useful, but WITHOUT
ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
FITNESS FOR A PARTICULAR PURPOSE. See the [LICENSE](LICENSE) file for
details.
