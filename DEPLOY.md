# Deploy on one EC2 server

This guide puts the whole app on one Amazon EC2 server in `eu-north-1`
(Stockholm). Three containers run on it:

- `caddy` gets a free HTTPS certificate and sends requests to the app.
  Only Caddy is open to the internet (ports 80 and 443).
- `app` is the FastAPI study assistant. It is not open to the internet.
- `qdrant` stores the document vectors. It is not open to the internet.

Documents (Qdrant) and quiz attempts (SQLite) are kept in Docker volumes, so
they stay after a restart.

Status: these steps were written but **not tested** end to end. The commands
were not run against AWS or on the server.

The server runs Docker's install script from get.docker.com as root when it
first starts. This is a trust choice: you trust that script and that website.

## What you need

- The AWS CLI v2, signed in with the profile `rag`.
- An OpenAI API key, and a Supadata API key if you want YouTube links.
- PowerShell on your computer. The commands on the server are Linux (bash).

Set the profile and Region once in each PowerShell window:

```powershell
$env:AWS_PROFILE = "rag"
$env:AWS_DEFAULT_REGION = "eu-north-1"
```

## 1. Choose the server size

| Type | Memory | Trade-off |
|---|---|---|
| `t3.small` (recommended) | 2 GiB | Enough for Qdrant, the app, Caddy, and the Docker build. Costs about twice as much as `t3.micro`. |
| `t3.micro` | 1 GiB | Cheaper, but the build and Qdrant can run out of memory. Add swap (step 4) if you use it. |

Both are "burstable": short busy periods are fine for one owner. The template
sets `CPUCredits: standard`. A `t3` server is "unlimited" by default, and it
can then bill you extra when it is busy for a long time. With `standard`, the
server just slows down when its credits run out. It cannot add charges.

For rough monthly prices, see the cost table in [README.md](README.md).

## 2. Create a key pair

The key pair lets you log in with SSH. The private key goes in your `.ssh`
folder, outside the project, so you cannot commit it by mistake.

```powershell
New-Item -ItemType Directory -Force "$HOME\.ssh" | Out-Null
$key = "$HOME\.ssh\rag-key.pem"
aws ec2 create-key-pair --key-name rag-key --key-type ed25519 --query KeyMaterial --output text | Out-File -Encoding ascii "$key"
icacls "$key" /inheritance:r /grant:r "$($env:USERNAME):(R)"
```

Keep the key file private. The key pair is not part of the template, so the
template never holds a private key.

## 3. Create the server with the template

The template `infra/rag.yaml` builds everything for the server:

- A firewall (security group). Port 22 (SSH) is open only to `SshCidr`, which
  is your own IP address. Ports 80 and 443 are open to everyone, because Caddy
  needs port 80 to get the certificate and sends HTTP visitors to HTTPS. No
  other port is open.
- One EC2 server with Ubuntu 24.04 and an encrypted 20 GiB gp3 disk.
- IMDSv2 only (a safer metadata setting), with a hop limit of 1. A request that
  the app is tricked into making then cannot read the server's AWS credentials.
- An Elastic IP address. It stays the same when you stop and start the server.
  Without it, the address (and so the HTTPS name) changes after each stop.
- Docker with the Compose plugin, installed when the server first starts.

First read the current Ubuntu 24.04 image ID, once, from the public SSM
parameter:

```powershell
$ami = aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id --query Parameter.Value --output text
$ami
```

Then create the server. Pass `ImageId` only now, at create time:

```powershell
$myIp = (Invoke-RestMethod https://checkip.amazonaws.com).Trim()
aws cloudformation deploy --stack-name rag --template-file infra/rag.yaml `
  --parameter-overrides KeyName=rag-key SshCidr="$myIp/32" InstanceType=t3.small ImageId=$ami
```

Use `InstanceType=t3.micro` for the smaller server. Do not use this command
for updates. See "Update the server" below.

The template does not look up the image again. Without that, a new Ubuntu
image could replace the server on a later update. A replacement deletes the
server disk and all your data.

Read the outputs:

```powershell
$ip = aws cloudformation describe-stacks --stack-name rag --query "Stacks[0].Outputs[?OutputKey=='PublicIp'].OutputValue" --output text
$id = aws cloudformation describe-stacks --stack-name rag --query "Stacks[0].Outputs[?OutputKey=='InstanceId'].OutputValue" --output text
$site = ($ip -replace '\.', '-') + ".sslip.io"
$site
```

`$site` is your free HTTPS name, for example `13-48-1-2.sslip.io`. The free
sslip.io service turns that name back into your IP address.

Changing `InstanceType` stops and restarts the server. The disk and the data
stay. Changing the image, or some other settings, replaces the server and
deletes its disk. "Update the server" below shows how to check for this first.

## 4. Check Docker on the server

Log in. Docker installs in the first minutes after the server starts.

```powershell
ssh -i "$key" ubuntu@$ip
```

On the server, wait until the setup is done, then check Docker:

```bash
cloud-init status --wait
docker compose version
```

If `docker` says "permission denied", log out and in again so that the
`docker` group applies.

Only for `t3.micro`: add 2 GiB of swap so the build does not run out of memory.

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

Then `exit`.

## 5. Copy the code

On your computer, in the project folder. `git archive` packs only committed
files, so your local `.env` is not copied. The file `rag.tar.gz` is ignored by
git. Delete it after the copy.

```powershell
git archive --format=tar.gz -o rag.tar.gz HEAD
scp -i "$key" rag.tar.gz ubuntu@${ip}:~
```

On the server:

```bash
mkdir -p ~/rag
tar -xzf ~/rag.tar.gz -C ~/rag
```

## 6. Create `.env` on the server

The settings live only on the server. Never commit this file.

First make two long random secrets on the server. Copy each output into `.env`
below:

```bash
openssl rand -base64 32   # for APP_PASSWORD
openssl rand -base64 32   # for QDRANT_API_KEY
```

```bash
nano ~/rag/.env
chmod 600 ~/rag/.env
```

Put these lines in it:

| Variable | What it is |
|---|---|
| `OPENAI_API_KEY` | Your OpenAI API key. |
| `APP_PASSWORD` | The password for the browser sign-in box. Use the first random value. |
| `QDRANT_API_KEY` | The key that Qdrant asks for. Use the second random value. |
| `SUPADATA_API_KEY` | Supadata key for YouTube links. Leave empty if you do not use YouTube. |
| `SITE_ADDRESS` | The name from step 3, for example `13-48-1-2.sslip.io`. |

`compose.yaml` sets `QDRANT_URL` and `STUDY_DB_PATH` for the containers, so you
do not need them here.

The app does not limit how many wrong passwords someone can try. Anyone on the
internet can reach the sign-in box, so the password must be long and random,
not one you made up.

Caddy refuses request bodies over 11 MB, so a very large upload stops before
it reaches the app.

## 7. Start the app

```bash
cd ~/rag
docker compose up -d --build
docker compose ps
```

Open `https://<your site name>/` in a browser. The browser asks for a user
name and password: use any user name and `APP_PASSWORD`. Caddy can take a
minute to get the certificate the first time.

The containers start again by themselves after a server restart
(`restart: unless-stopped`).

## Update the server

Use this to change the size or the SSH address (for example, when your home IP
address changes). Do not give `ImageId` here. The stack keeps its old value.

First make a change set. The flag `--no-execute-changeset` makes it, but does
not run it:

```powershell
$myIp = (Invoke-RestMethod https://checkip.amazonaws.com).Trim()
aws cloudformation deploy --stack-name rag --template-file infra/rag.yaml `
  --no-execute-changeset `
  --parameter-overrides KeyName=rag-key SshCidr="$myIp/32" InstanceType=t3.small
```

The command prints the change set name (a name like
`awscli-cloudformation-package-deploy-...`). Put it in a variable and list the
changes:

```powershell
$cs = "<the change set name from the output>"
aws cloudformation describe-change-set --stack-name rag --change-set-name $cs --query "Changes[].ResourceChange.[LogicalResourceId,Action,Replacement]" --output table
```

Look at the row for `Instance`. If `Replacement` is `True`, **stop**. That
change deletes the server disk and all your data. Delete the change set and ask
for help. `Replacement` of `False` or `Conditional` needs care: `Conditional`
can still replace the server.

```powershell
aws cloudformation delete-change-set --stack-name rag --change-set-name $cs
```

If the server is not replaced, make a backup (see "Back up the data"). Then run
the change set:

```powershell
aws cloudformation execute-change-set --stack-name rag --change-set-name $cs
aws cloudformation wait stack-update-complete --stack-name rag
```

## Update the app

To update the app, repeat step 5 (new archive,
copy, unpack over the old files), then on the server:

```bash
cd ~/rag
docker compose up -d --build
```

Unpacking over the old folder does not delete files that you removed from the
project. `.env` and the data volumes are kept.

## See the logs

```bash
cd ~/rag
docker compose logs -f app
docker compose logs caddy
docker compose logs qdrant
```

## Back up the data

The volumes are named after the folder (`rag`): `rag_qdrant_data` (documents)
and `rag_study_data` (quiz attempts). Keep the backups in `~/backups`, not in
`~/rag`. The folder `~/rag` is the Docker build folder, so a backup in it would
go into the build. Stop the app and Qdrant first so the files do not change
during the copy:

```bash
mkdir -p ~/backups
cd ~/rag
docker compose stop app qdrant
docker run --rm -v rag_qdrant_data:/data -v ~/backups:/backup alpine:3.20 tar -czf /backup/qdrant_data.tgz -C /data .
docker run --rm -v rag_study_data:/data -v ~/backups:/backup alpine:3.20 tar -czf /backup/study_data.tgz -C /data .
docker compose start qdrant app
```

Copy the backups to your computer, outside the project folder (in PowerShell).
Backups hold your documents, so keep them private. The project folder ignores
`*.tgz` files as a second safety net.

```powershell
$backup = "$HOME\rag-backups"
New-Item -ItemType Directory -Force "$backup" | Out-Null
scp -i "$key" "ubuntu@${ip}:~/backups/*.tgz" "$backup"
```

## Restore the data

Use this on a new server, or after data loss. The server must have Docker, the
code (step 5), and `.env` (step 6). Start the stack once with
`docker compose up -d --build` so the volumes exist.

Copy the two backup files to the server (PowerShell):

```powershell
ssh -i "$key" ubuntu@$ip "mkdir -p ~/backups"
scp -i "$key" "$backup\qdrant_data.tgz" "$backup\study_data.tgz" "ubuntu@${ip}:~/backups/"
```

On the server, stop the app and Qdrant. Then replace the volume contents. The
`rm -rf` deletes what is in the volume now.

```bash
cd ~/rag
docker compose stop app qdrant
docker run --rm -v rag_qdrant_data:/data -v ~/backups:/backup alpine:3.20 sh -c "rm -rf /data/* && tar -xzf /backup/qdrant_data.tgz -C /data"
docker run --rm -v rag_study_data:/data -v ~/backups:/backup alpine:3.20 sh -c "rm -rf /data/* && tar -xzf /backup/study_data.tgz -C /data"
docker compose start qdrant app
```

Check the result. Open the web page, or call `GET /documents` with your
password. The list must show your documents.

## Stop the costs

- **Pause:** stop the server. You do not pay for the server while it is stopped,
  but you still pay for the disk and the Elastic IP address.

  ```powershell
  aws ec2 stop-instances --instance-ids $id
  aws ec2 start-instances --instance-ids $id
  ```

- **Remove everything:** deleting the stack deletes the server, its disk, **and
  all your data**. Back up first (see "Back up the data"). The command deletes
  the server, the firewall, and the Elastic IP address together.

  ```powershell
  aws cloudformation delete-stack --stack-name rag
  aws cloudformation wait stack-delete-complete --stack-name rag
  aws ec2 delete-key-pair --key-name rag-key
  Remove-Item "$key"
  ```

  The key pair is not in the stack, so the last two lines remove it.

AWS charges for public IPv4 addresses, also an Elastic IP address that is not
in use. Deleting the stack releases it. Check the cost in the AWS Billing and
Cost Management console.

## Known limits

- One server: if it fails, the app is down until you start a new one from a backup.
- sslip.io is a free third-party name service. If it is down, the name does not work.
- Let's Encrypt limits how many certificates a domain gets each week. sslip.io
  names are shared by many users, so the first certificate can fail. Not tested.
- No limit on password guesses. Use a long random `APP_PASSWORD` (step 6).
- DNS rebinding: a website link is checked, then fetched with a second DNS
  lookup, so a host that changes its answer can still reach a private address.
  IMDSv2 (step 3), the Qdrant API key (step 6), and the 11 MB body limit in
  Caddy reduce the harm.
