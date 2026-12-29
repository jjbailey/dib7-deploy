# Keep HashiCorp Vault in sync with Ansible Vault

To install a self-hosted Vault server for this workflow, see
[`vault-install.md`](vault-install.md). This guide covers the client CLI and
sync process once a Vault server is available.

`dib7` owns the provider settings and credentials in its encrypted files.
They live in dib7's vault directory: `$DIB7_VAULT_DIR` when set, else
`$ARTIFACT_ROOT/vaults` (default `/work/dib7/vaults`). If that directory is
missing and the sibling `dib7` checkout's `vaults/` contains a `*.yml`
file, sync uses that legacy directory. Each provider's encrypted file is
named `<provider>.yml` within the selected directory.

Those Ansible Vault files are the source of truth. This repository can mirror
each complete document into HashiCorp Vault KV v2, where the Terraform
wrappers read their credentials. Edit the Ansible Vault file first, then sync
it:

```bash
~/.dib7/bin/python -m pip install -r requirements.txt
~/.dib7/bin/python bin/sync-ansible-vault-to-hashicorp.py aws
~/.dib7/bin/python bin/sync-ansible-vault-to-hashicorp.py azure
~/.dib7/bin/python bin/sync-ansible-vault-to-hashicorp.py gcp
~/.dib7/bin/python bin/sync-ansible-vault-to-hashicorp.py openstack
~/.dib7/bin/python bin/sync-ansible-vault-to-hashicorp.py vsphere
```

## Configure the HashiCorp Vault CLI on the client

This repository does not set Vault server or authentication environment
variables. The Terraform wrappers invoke `vault kv get`, passing the current
shell environment to the Vault CLI. Configure the endpoint in the shell where
you run the wrappers, such as in your shell profile or a private environment
file outside this repository:

```bash
export VAULT_ADDR="https://vault.example.com:8200"
# Optional when the Vault server uses a private certificate authority:
export VAULT_CACERT="$HOME/.config/vault/ca.pem"
```

Replace the example address and CA path with your Vault server's values. The
Vault CLI uses the system certificate store by default; `VAULT_CACERT` points
it to a PEM CA certificate when needed. Do not disable TLS verification for
normal use.

Authenticate with an auth method enabled by your Vault server, for example
`vault login` or `vault login -method=oidc`. The CLI's default token helper
caches the resulting token in `~/.vault-token`, so you usually do not need to
export `VAULT_TOKEN`. If you do provide `VAULT_TOKEN` for automation, supply it
through a secure runtime environment and never commit it to this repository.
The wrappers use that token for the Vault read, then remove it before starting
Terraform. An exported `VAULT_TOKEN` takes precedence over `~/.vault-token`, so
a stale one in your shell profile overrides a fresh `vault login`; run
`vault token lookup` to see which token is in effect. When Vault reports
`permission denied` or `invalid token`, unset or refresh `VAULT_TOKEN` and log
in again; the wrappers do not fall back to another token.

The `DIB7_VAULT_*` settings below configure KV mount and secret paths; they do
not configure the Vault server address or authentication.

The sync command uses `ansible-vault view` to decrypt the source file. If you
set the Ansible Vault setting `VAULT_PASSWORD_FILE`, it
must name an existing file. Otherwise the command uses `~/.dib-vault-pass`
when present or lets Ansible Vault prompt for the password. It validates the
decrypted YAML and streams it to the Vault CLI over stdin. Failed
writes report the exit status and a fixed HTTP summary when available. Use
`--dry-run` to decrypt and validate without writing. The Azure vault must
contain an `azure_projects` mapping; unlike the other providers, it never had
a legacy flat form. The `dib7-deploy-vault-sync` policy grants one trusted
operator `create`, `read`, and `update` access to the five KV v2 data paths, so
the same token can sync credentials and run Terraform. The provider read
policies are for Terraform identities that must not write secrets. Writing a
policy only creates it in Vault; attach the intended policy to the identity or
auth role that will use it.

By default, the exact Ansible mappings are mirrored here:

| Ansible source  | HashiCorp KV v2 path               |
| --------------- | ---------------------------------- |
| `aws.yml`       | `secret/dib7-deploy/aws`       |
| `azure.yml`     | `secret/dib7-deploy/azure`     |
| `gcp.yml`       | `secret/dib7-deploy/gcp`       |
| `openstack.yml` | `secret/dib7-deploy/openstack` |
| `vsphere.yml`   | `secret/dib7-deploy/vsphere`   |

Override the KV mount with `--kv-mount` or `DIB7_VAULT_KV_MOUNT`. Override a
provider path with `--secret-path` or `DIB7_VAULT_AWS_SECRET_PATH` /
`DIB7_VAULT_AZURE_SECRET_PATH` / `DIB7_VAULT_GCP_SECRET_PATH` /
`DIB7_VAULT_OPENSTACK_SECRET_PATH` / `DIB7_VAULT_VSPHERE_SECRET_PATH`; keep the
corresponding Terraform runner setting aligned with that path.

The AWS runner selects an entry from `aws_projects` using its Ansible key, AWS
account ID, or profile. The Azure runner selects from `azure_projects` by
Ansible key or subscription ID. The GCP runner selects from `gcp_projects` by Ansible
key or GCP project ID. The vSphere runner
matches explicit `--target-vcenter` selectors against a `vsphere_projects`
key or hostname. With no explicit selector, flat legacy vCenter credentials
take precedence when present, matching dib7; otherwise a single mapped
entry is selected automatically. For multiple mapped entries, pass
`--target-project` or `--target-vcenter` before the Terraform command, or set
the corresponding AWS, Azure, GCP, or vSphere target environment variable. OpenStack
matches a project key, project name, or project ID using `--target-project` or
`DIB7_OPENSTACK_TARGET_PROJECT`; with no explicit selector, legacy
`openstack_auth` credentials take precedence when present, matching dib7.
Otherwise one `openstack_projects` entry is selected automatically.

Other options: `--source-file` syncs a file other than
`<provider>.yml` in that vault directory, and `--vault-bin` names the HashiCorp Vault
CLI executable. The script looks for `ansible-vault` in `$DIB7_VENV_BIN`
(default `~/.dib7/bin`) before searching `PATH`.

Create the sync policy with:

```bash
vault policy write dib7-deploy-vault-sync policies/dib7-deploy-vault-sync.hcl
```

If a sync fails with `HTTP 403 (permission denied)`, check the token currently
used by the CLI and its access to the AWS secret path:

```bash
vault token lookup
vault token capabilities secret/data/dib7-deploy/aws
```

The capability check should include `create` and `update`. If it says `deny`,
the sync policy has not been attached to this token. From an admin session,
create a short-lived sync token:

```bash
unset VAULT_TOKEN
vault login
vault token create -policy=dib7-deploy-vault-sync -ttl=1h
```

At the first hidden prompt, enter the initial root token or another admin
token. Copy the new token from the `vault token create` output, then log in
with that token and confirm its policy:

```bash
unset VAULT_TOKEN
vault login
vault token lookup
vault token capabilities secret/data/dib7-deploy/aws
```

The lookup should list `dib7-deploy-vault-sync` under `policies`, and the
capability check should include `create` and `update`. Do not share or save
either token in the repository. If the capability check still says `deny`,
confirm `VAULT_ADDR` points to the intended server and that the sync policy
was written there. If the capability check allows the write but syncing still
returns 403, check `DIB7_VAULT_KV_MOUNT` and
`DIB7_VAULT_AWS_SECRET_PATH` for overrides that point to a different path.
For regular use, attach the sync policy to the identity or auth role used for
syncing instead of using a short-lived token.

The source file remains encrypted in `dib7`. HashiCorp Vault is a runtime
mirror, not an independent place to edit these provider settings. Vault KV
keeps version history for each sync. Each sync replaces the active data at its
provider path with the complete source document and creates a new KV version;
older versions remain available for rollback. Synchronize after each source
change.
