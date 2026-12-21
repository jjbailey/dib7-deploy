# AWS Instance Environment

This root module launches one EC2 instance from an AMI entry selected by
`bin/generate-aws-tfvars.py`. The catalog-derived variables identify the image;
launch settings such as instance type, subnet, security groups, key pair, and
instance profile are supplied separately.

Use [`bin/terraform-aws.py`](../../bin/terraform-aws.py) to run plans and
applies. It reads AWS credentials from Vault, reuses a supplied session token
or obtains a session through `GetSessionToken` or `AssumeRole`, then passes
those credentials to Terraform through the process environment. When an account
ID is available from the target, Vault entry, or role ARN, it checks the STS
identity against that account before Terraform runs. The provider region
comes from the selected catalog image. The catalog's `image_project` is kept as
image-owner metadata; it does not restrict the AWS account used to launch the
instance. See [`doc/vault-aws.md`](../../doc/vault-aws.md) for setup.

Terraform's local state file lives at `inventory/aws/terraform.tfstate` (default
workspace; named workspaces use
`inventory/aws/terraform.tfstate.d/<workspace>/terraform.tfstate`), beside the
generated tfvars and outside the source tree. Back up that state with the
local inventory it belongs to. See [`doc/state-management.md`](../../doc/state-management.md)
for named workspaces and external state backups.

From the repository root, install the AWS helper dependency into `~/.dib7`:

```bash
~/.dib7/bin/python -m pip install -r requirements.txt
```

## Find and deploy a published image

Use the `dib7` catalog report to see the published AWS images and their
versions. From the `dib7-deploy` repository root:

```bash
python3 ../dib7/bin/list-image-catalog.py \
  --provider aws --image ubuntu24045-base
```

To deploy `ubuntu24045-base`, set `VERSION` to the current published version
for the account and region shown in the catalog report. The generator selects
the newest matching published row. The check stops this example if the
selection has changed.

```bash
set -e
: "${AWS_TARGET_PROJECT:?Set the target AWS account ID}"
: "${AWS_CATALOG_PROJECT:?Set the AWS account ID that owns the AMI}"
: "${VERSION:?Set the published version from the catalog report}"
AWS_REGION=us-west-2
IMAGE=ubuntu24045-base
VARSFILE="../../inventory/aws/${IMAGE}-project-${AWS_CATALOG_PROJECT}.tfvars"
WORKSPACE="aws-${AWS_TARGET_PROJECT}-${AWS_REGION}-${IMAGE}"

python3 bin/generate-aws-tfvars.py "$IMAGE" \
  --region "$AWS_REGION" --project "$AWS_CATALOG_PROJECT"
grep -Fx "image_version = \"$VERSION\"" \
  "inventory/aws/${IMAGE}-project-${AWS_CATALOG_PROJECT}.tfvars" > /dev/null

~/.dib7/bin/python bin/terraform-aws.py init
~/.dib7/bin/python bin/terraform-aws.py workspace select -or-create "$WORKSPACE"
~/.dib7/bin/python bin/terraform-aws.py \
  --target-project="$AWS_TARGET_PROJECT" plan \
  -var-file="$VARSFILE" -var='instance_name=ubuntu24045-example'
```

Review the plan, then run the same command with `apply` instead of `plan`.
This example uses the default instance type and network settings. Supply
launch settings for the intended subnet, security groups, public IP, and key
pair when needed; see the guidance below. `AWS_CATALOG_PROJECT` identifies
the AMI owner and can differ from `AWS_TARGET_PROJECT`, the account where the
instance will be created. For a private AMI, the owner must grant launch
permission to the target account in the AMI's region. If the backing snapshots
are encrypted, the target account also needs access to the customer managed
KMS key. AWS does not support sharing AMIs backed by snapshots encrypted with
the default AWS managed key.
[EC2 AMI sharing requirements](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/sharingamis-explicit.html).

Set `subnet_id` and `vpc_security_group_ids` to select an explicit network.
Without them, AWS selects the default network where available. A default
security group commonly allows inbound traffic only from other instances using
that same group, which does not permit public SSH; check the group in your
account. For SSH access,
use a subnet with a public IP and internet-gateway route, a security group that
allows TCP port 22 from your client CIDR, and an EC2 key pair you have the
private key for. If the catalog provides `image_ssh_username` and `key_name` is
omitted, Terraform uses that username as the EC2 key pair name by convention;
the pair must exist in the target AWS account and region. Set `key_name`
explicitly in the launch settings to override the convention. Run `apply` only
after reviewing the plan.

The checked-in smoke-test settings set `key_name = "cloud"`; the catalog
username default is used only when no explicit key-pair name is supplied.

For repeatable launch settings, store them in a second private tfvars file under
`inventory/aws/`, separate from the catalog-generated file. The AWS smoke script
uses `inventory/aws/ubuntu26041-test.settings.tfvars` for the example image.
For example,
`inventory/aws/ubuntu26041-test.settings.tfvars` can contain:

```hcl
instance_name          = "ubuntu26041-test"
instance_type          = "t3.small"
subnet_id              = "subnet-REPLACE_ME"
vpc_security_group_ids = ["sg-REPLACE_ME"]
key_name               = "REPLACE_ME"
associate_public_ip_address = true
```

Pass both files to Terraform with `-var-file`. The launch settings can also be
provided as individual `-var` arguments when running a one-off plan.

### Launch variables

All are optional. `instance_name` and `key_name` default from the catalog
(logical image name and SSH username).

| Variable                      | Default              | Purpose                             |
| ----------------------------- | -------------------- | ----------------------------------- |
| `instance_name`               | image logical name   | EC2 `Name` tag                      |
| `instance_type`               | `t3.small`           | must support the image architecture |
| `subnet_id`                   | AWS default network  | VPC subnet                          |
| `vpc_security_group_ids`      | AWS default group    | security groups to attach           |
| `key_name`                    | catalog SSH username | existing EC2 key pair               |
| `associate_public_ip_address` | AWS default          | public IPv4 override                |
| `iam_instance_profile`        | none                 | existing instance profile name      |
| `metadata_http_tokens`        | `required` (IMDSv2)  | `optional` also allows IMDSv1       |
| `tags`                        | `{}`                 | additional instance tags            |

## Updating to a new image

The instance's `ami` cannot change in place, so applying tfvars regenerated
for a newer AMI **destroys the running instance and creates a new one**. Plan
first and check for `must be replaced`.

The wrapper warns when generated image tfvars or a saved plan are stale.
Older AMIs can still be deployed while they are available. Set
`DIB7_STRICT_CATALOG=1` to stop on catalog check failures. See the shared
[catalog checks](../../bin/README.md#catalog-checks) for details.
