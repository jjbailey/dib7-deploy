# Install HashiCorp Vault from scratch

This guide assumes there is no Vault server, CA certificate, or server
certificate yet. It sets up one Ubuntu or Debian Vault server and one separate
admin/tools machine. The admin/tools machine creates a local CA and keeps the
CA private key. The server stores Vault data under `/opt/vault/data`, uses TLS
files under `/opt/vault/tls`, and runs as the systemd `vault` service. These
paths and the file storage backend match the current single-node setup.

This setup has no high availability. For a production cluster, use HashiCorp's
[deployment guidance](https://developer.hashicorp.com/vault/docs/deploy). Do not
use Vault's development mode for persistent credentials; it uses in-memory
storage and insecure defaults.

## Quick install with Ansible

The playbook [`playbooks/vault-install.yml`](../playbooks/vault-install.yml)
carries out every step below except creating limited tokens and revoking the
root token (the end of step 8). It needs `ansible-core` and OpenSSL on the
admin machine, and an SSH login with `sudo` on the server. Run it from the
repository root.

For a Vault server on another machine, give the address that clients will use.
The comma after it is required:

```bash
ansible-playbook -i vault.example.com, playbooks/vault-install.yml
```

To install Vault on the machine you are logged in to:

```bash
ansible-playbook -i localhost, -c local playbooks/vault-install.yml
```

Useful options:

| Option                                             | Use                                                 |
| -------------------------------------------------- | --------------------------------------------------- |
| `-u name`                                          | SSH login on the server, when it differs from yours |
| `-K`                                               | Ask for the `sudo` password                         |
| `-e vault_extra_sans=vault.example.com,192.0.2.10` | More names or IPv4 addresses that clients use       |
| `-e vault_address=192.0.2.10`                      | Address to advertise, when the default is wrong     |
| `-e vault_admin_dir=$HOME/.config/vault-lab`       | Keep a second Vault server's files apart            |

What to expect:

1. On the first run it asks you to choose a CA passphrase. Save it.
2. It installs Vault, creates the certificates, and starts, initializes and
   unseals the server.
3. It enables `secret/` and writes the policies from `policies/`.
4. It prints the `VAULT_ADDR` and `VAULT_CACERT` settings to use, and the name
   of the file that holds the unseal key and root token
   (`~/.config/vault/<host>-init.json`, readable only by you).

**Copy the unseal key and root token to a password manager, then delete that
file.** Without the unseal key, the data in Vault cannot be recovered.

You can run the playbook again at any time, from the same admin machine. It
changes only what differs, and it unseals Vault after a reboot. If the saved
file is gone, it asks for the unseal key and root token when it needs them.
Names already in the certificate are kept; add `-e vault_keep_sans=false` to
drop the ones you do not list.

It also works on a server that was set up by hand with the steps below. It stops
and explains why, leaving Vault as it was, if:

- the server uses another CA, or stores its data somewhere other than
  `/opt/vault/data`
- `/etc/vault.d/vault.hcl` has settings that the playbook would remove
- a restart is needed and Vault takes more than one key to unseal

The rest of this guide explains the same installation by hand.

## Before starting

You need:

- A server running Ubuntu or Debian, with an administrator account that can use
  `sudo`.
- An admin/tools machine with OpenSSL, SSH, and `scp`. It can also be the
  machine where you run this repository's Terraform wrappers.
- An SSH login from the admin/tools machine to the Vault server using an
  ordinary server account. The SSH account is not the `vault` service account.
- A DNS name or IP address that tools can use to reach the Vault server. Add
  that address to the server certificate's SAN in the certificate step.

The Vault listener below binds to all IPv4 interfaces on TCP 8200. Use the
server or network firewall to allow that port only from clients that need Vault.

## 1. Install Vault on the server

Run these commands on the Vault server to install the package from HashiCorp's
signed apt repository:

```bash
sudo apt update
sudo apt install -y gpg wget
wget -O- https://apt.releases.hashicorp.com/gpg |
    sudo gpg --dearmor -o /usr/share/keyrings/hashicorp-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(grep -oP '(?<=UBUNTU_CODENAME=).*' /etc/os-release || lsb_release -cs) main" |
    sudo tee /etc/apt/sources.list.d/hashicorp.list
sudo apt update
sudo apt install -y vault
vault version
```

The package installs `/usr/bin/vault`, creates the `vault` service account, and
provides `vault.service`. The `vault` account runs the server and is not an SSH
login account.

## 2. Create the server configuration

On the Vault server, create the data and TLS directories with the service
account as owner:

```bash
sudo install -d -o vault -g vault -m 0700 /opt/vault/data /opt/vault/tls
```

Edit `/etc/vault.d/vault.hcl` and replace the starter configuration with:

```hcl
ui = true

storage "file" {
  path = "/opt/vault/data"
}

listener "tcp" {
  address       = "0.0.0.0:8200"
  tls_cert_file = "/opt/vault/tls/tls.crt"
  tls_key_file  = "/opt/vault/tls/tls.key"
}
```

The file backend stores Vault's encrypted data on this server and does not
provide high availability. The listener accepts connections on every IPv4
interface; firewall rules control which clients can reach it.

## 3. Create a local CA on the admin/tools machine

The CA certificate and server certificate are different files. Vault presents
the server certificate; clients use the CA certificate to verify it. Keep the
CA private key on the admin/tools machine, protect it with its passphrase, and
back it up securely. Do not copy the CA private key to the Vault server or to
other clients.

On the admin/tools machine, create a protected directory and generate an
encrypted CA private key plus its public certificate. OpenSSL prompts for a
passphrase for the private key:

```bash
umask 077
install -d -m 0700 "$HOME/.config/vault/pki"
openssl genpkey -aes-256-cbc -algorithm RSA -pkeyopt rsa_keygen_bits:4096 \
    -out "$HOME/.config/vault/pki/ca.key"
openssl req -x509 -new -sha256 \
    -key "$HOME/.config/vault/pki/ca.key" \
    -days 3650 \
    -out "$HOME/.config/vault/dib7-local-vault-ca.crt" \
    -subj "/CN=Local Vault CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign"
```

The CA certificate is now at
`$HOME/.config/vault/dib7-local-vault-ca.crt`. That is the file to configure as
`VAULT_CACERT` on this machine and distribute to other clients. A CA certificate
is public; its matching `ca.key` is private.

## 4. Create a server key and certificate request

On the Vault server, generate its private key and certificate signing request
(CSR). The private key stays on the server:

```bash
sudo -u vault sh -c 'umask 077 ; openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out /opt/vault/tls/tls.key'
sudo -u vault openssl req -new \
    -key /opt/vault/tls/tls.key \
    -out /tmp/vault-server.csr \
    -subj "/CN=Vault Server"
```

The CSR is public, but it is created as the `vault` service account. On the
Vault server, copy it to the SSH login user's home directory so that account can
transfer it. Enter the ordinary SSH login name, not `vault`:

```bash
read -r -p "SSH login user on Vault server: " VAULT_SSH_USER
VAULT_SSH_HOME="$(getent passwd "$VAULT_SSH_USER" | cut -d: -f6)"
test -n "$VAULT_SSH_HOME"
sudo install -o "$VAULT_SSH_USER" -g "$(id -gn "$VAULT_SSH_USER")" -m 0644 \
    /tmp/vault-server.csr "$VAULT_SSH_HOME/vault-server.csr"
```

## 5. Sign the server certificate

On the admin/tools machine, enter the ordinary SSH login and reachable server
address, then copy the CSR from that user's home directory:

```bash
read -r -p "SSH login user on Vault server: " VAULT_SSH_USER
read -r -p "Vault server DNS name or IP: " VAULT_SSH_HOST
scp "${VAULT_SSH_USER}@${VAULT_SSH_HOST}:~/vault-server.csr" \
    "$HOME/.config/vault/pki/vault-server.csr"
```

Create a certificate extension file. The SAN list must include every address
that clients will use. `localhost` and `127.0.0.1` cover tools running on the
Vault server itself. Add a `DNS.2` entry or an `IP.2` entry for the reachable
server address used by remote tools. This is the step that is easiest to miss:
without that entry, Vault works on the server itself but every remote client
fails with a certificate error.

```bash
cat > "$HOME/.config/vault/pki/server.ext" <<'SERVER_EXT'
[server_cert]
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid
subjectAltName=@alt_names

[alt_names]
DNS.1=localhost
IP.1=127.0.0.1
# Add the DNS name or IP address used by remote clients here.
SERVER_EXT
```

Edit `server.ext` and add the needed SAN before signing. For a DNS address use
`DNS.2=...`; for an IP address use `IP.2=...`. Replace the dots with the real
address used by clients. If that address is absent from the SAN, TLS hostname
verification will fail.

Sign the CSR with the CA. OpenSSL prompts for the CA private key passphrase:

```bash
openssl x509 -req \
    -in "$HOME/.config/vault/pki/vault-server.csr" \
    -CA "$HOME/.config/vault/dib7-local-vault-ca.crt" \
    -CAkey "$HOME/.config/vault/pki/ca.key" \
    -CAserial "$HOME/.config/vault/pki/ca.srl" \
    -CAcreateserial \
    -out "$HOME/.config/vault/pki/tls.crt" \
    -days 825 -sha256 \
    -extfile "$HOME/.config/vault/pki/server.ext" \
    -extensions server_cert
```

Verify that the server certificate chains to the new CA:

```bash
openssl verify -CAfile "$HOME/.config/vault/dib7-local-vault-ca.crt" \
    "$HOME/.config/vault/pki/tls.crt"
```

## 6. Install the certificates and start Vault

Still on the admin/tools machine, copy the public server certificate and CA
certificate to temporary files on the Vault server:

```bash
scp "$HOME/.config/vault/pki/tls.crt" \
    "${VAULT_SSH_USER}@${VAULT_SSH_HOST}:/tmp/vault-server.crt"
scp "$HOME/.config/vault/dib7-local-vault-ca.crt" \
    "${VAULT_SSH_USER}@${VAULT_SSH_HOST}:/tmp/vault-ca.crt"
```

On the Vault server, install those certificates. The CA certificate goes in
`/etc/vault.d/dib7-local-ca/ca.crt`; Vault's listener uses the separate server
certificate and private key under `/opt/vault/tls`:

```bash
sudo install -d -o root -g root -m 0700 /etc/vault.d/dib7-local-ca
sudo install -o root -g root -m 0644 /tmp/vault-ca.crt \
    /etc/vault.d/dib7-local-ca/ca.crt
sudo install -o vault -g vault -m 0644 /tmp/vault-server.crt \
    /opt/vault/tls/tls.crt
sudo chown vault:vault /opt/vault/tls/tls.key
sudo chmod 0600 /opt/vault/tls/tls.key
sudo rm -f /tmp/vault-server.csr /tmp/vault-server.crt /tmp/vault-ca.crt
sudo chown vault:vault /etc/vault.d/vault.hcl
sudo chmod 0644 /etc/vault.d/vault.hcl
sudo systemctl enable vault
sudo systemctl restart vault
sudo systemctl status vault
```

The service should show `active (running)`. Check startup errors with
`sudo journalctl -u vault`. The listener is bound to all IPv4 interfaces, so
allow TCP 8200 through the firewall only from intended clients.

The current configuration leaves `api_addr` unset; Vault autodetects its API
address and logs a warning. For remote clients, set `api_addr` in
`/etc/vault.d/vault.hcl` to the same DNS name or IP used in the server
certificate SAN, then restart the service.

## 7. Configure the Vault CLI and unseal

On the admin/tools machine that created the CA certificate, set the CA path and
the server address. If this CLI runs on the Vault server, use loopback. If it
runs elsewhere, use the reachable DNS name or IP that you added to the
certificate SAN:

```bash
export VAULT_CACERT="$HOME/.config/vault/dib7-local-vault-ca.crt"
read -r -p "Vault server DNS name or IP in certificate SAN: " VAULT_SERVER_ADDRESS
export VAULT_ADDR="https://${VAULT_SERVER_ADDRESS}:8200"
vault status
```

For tools running on the Vault server itself, set
`VAULT_ADDR="https://127.0.0.1:8200"`. For another client, copy only
`dib7-local-vault-ca.crt` from the admin/tools machine over an authenticated
channel and set `VAULT_CACERT` to its local path. Do not copy `ca.key`.
If you want to run the CLI on the Vault server, copy the CA certificate there
as well; the root-owned copy under `/etc/vault.d/dib7-local-ca/` is not readable
by ordinary users.

A new Vault should report `Initialized: false`. Initialize this single-operator
setup with one Shamir key share and one required share:

```bash
vault operator init -key-shares=1 -key-threshold=1
```

Store the displayed unseal key and initial root token securely and separately.
Do not put them in this repository. Then unseal Vault:

```bash
vault operator unseal
vault status
```

`vault status` should report `Sealed: false`. Vault seals on service restarts
with this Shamir setup, so run `vault operator unseal` again after a restart.
One share held by one operator matches the current single-operator setup; use a
multi-share threshold and separate key holders for multi-operator or production
use. See HashiCorp's [initialization documentation](https://developer.hashicorp.com/vault/docs/commands/operator/init).

## 8. Prepare Vault for dib7-deploy

Log in with the initial root token for bootstrap administration and check the
`secret/` mount:

```bash
vault login
vault secrets list -detailed
```

Use the initial root token for this setup step, not the limited sync token.
Enabling or upgrading a secrets engine requires administrative permissions.

This repository expects `secret/` to be a KV version 2 mount. If it does not
exist, enable it:

```bash
vault secrets enable -path=secret kv-v2
```

If `secret/` already exists as KV v1, upgrade it deliberately before syncing;
do not disable or replace a mount that contains data. See HashiCorp's
[KV v2 setup and upgrade guidance](https://developer.hashicorp.com/vault/docs/secrets/kv/kv-v2/setup).

From the repository root, create the included sync/operator and provider read
policies:

```bash
vault policy write dib7-deploy-vault-sync policies/dib7-deploy-vault-sync.hcl
vault policy write dib7-deploy-aws-read policies/dib7-deploy-aws-read.hcl
vault policy write dib7-deploy-azure-read policies/dib7-deploy-azure-read.hcl
vault policy write dib7-deploy-gcp-read policies/dib7-deploy-gcp-read.hcl
vault policy write dib7-deploy-openstack-read policies/dib7-deploy-openstack-read.hcl
vault policy write dib7-deploy-vsphere-read policies/dib7-deploy-vsphere-read.hcl
```

The `dib7-deploy-vault-sync` policy lets one trusted operator both sync
and read provider data. It does not allow Vault administration or secret
deletion. From an admin session, create a short-lived test token:

```bash
vault token create -policy=dib7-deploy-vault-sync -ttl=1h
```

Copy the displayed token, then authenticate with it at the hidden prompt and
confirm the policy is attached before syncing or running Terraform:

```bash
unset VAULT_TOKEN
vault login
vault token lookup
```

The lookup should list `dib7-deploy-vault-sync` under `policies`. Check
the token's capabilities on a provider path before use:

```bash
vault token capabilities secret/data/dib7-deploy/vsphere
```

It should include `create`, `read`, and `update`. For recurring use, configure
an auth method and attach this policy to the operator's auth role. Use a
provider read policy for a Terraform identity that should not write secrets.
Tokens created with `vault token create` are children of the admin token;
revoking the admin token also revokes these test tokens and its other children.

Only revoke the bootstrap root token after you have configured and tested a
separate admin authentication method. To revoke it, log in with the initial
root token again, verify `vault token lookup` shows the `root` policy, then
run `vault token revoke -self`. This revokes the token currently logged in and
its child tokens. Do not run it while logged in with a sync or read token.
See HashiCorp's [`token revoke` command](https://developer.hashicorp.com/vault/docs/commands/token/revoke).

Because this server uses file storage, back up its data and configuration
offline with the service stopped. Protect the encrypted data, TLS private key,
CA private key, and unseal key. See HashiCorp's [storage backup guidance](https://developer.hashicorp.com/vault/docs/concepts/storage#backups)
and [file backend documentation](https://developer.hashicorp.com/vault/docs/configuration/storage/filesystem).

## References

- [Install Vault](https://developer.hashicorp.com/vault/install)
- [Vault TCP listener and TLS](https://developer.hashicorp.com/vault/docs/configuration/listener/tcp)
- [Vault file storage](https://developer.hashicorp.com/vault/docs/configuration/storage/filesystem)
- [OpenSSL `genpkey`](https://docs.openssl.org/master/man1/openssl-genpkey/)
- [OpenSSL `req`](https://docs.openssl.org/master/man1/openssl-req/)
- [OpenSSL `x509`](https://docs.openssl.org/master/man1/openssl-x509/)
