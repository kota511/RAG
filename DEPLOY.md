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

First confirm your Region. Open AWS Settings, then View all projects >
Overview > Additional Info > Region. This guide uses `eu-north-1`. If your
project shows another Region, use that one in every command.

Set the profile and Region once in each PowerShell window:

```powershell
$env:AWS_PROFILE = "rag"
$env:AWS_DEFAULT_REGION = "eu-north-1"
```

### If you open a new PowerShell window

A new window loses the variables from earlier steps, and it does not start in
your project folder. The commands in this guide use paths like
`infra/rag.yaml`, so they must run from the project folder. Move there first,
then set the variables again. Use your own folder (`D:\Projects\RAG` is an
example) and your own values for `$ip` and `$id` (steps 3 and 4 show how to
read them):

```powershell
cd D:\Projects\RAG   # set this to your project folder
$env:AWS_PROFILE = "rag"
$env:AWS_DEFAULT_REGION = "eu-north-1"
$key = "$HOME\.ssh\rag-key.pem"
$ip = aws cloudformation describe-stacks --stack-name rag --query "Stacks[0].Outputs[?OutputKey=='PublicIp'].OutputValue" --output text
$id = aws cloudformation describe-stacks --stack-name rag --query "Stacks[0].Outputs[?OutputKey=='InstanceId'].OutputValue" --output text
$site = ($ip -replace '\.', '-') + ".sslip.io"
$backup = "$HOME\rag-backups"
```

### The Free plan ends

The AWS Free plan has a $100 credit. The plan ends after six months or when
the credit is used up, whichever comes first. With `t3.small` the credit lasts
about 4.7 months. With `t3.micro` it lasts about 7.6 months, so the six-month
end comes first. After the plan ends, the account closes automatically. You
lose access to your resources and data. AWS keeps your content for 90 days.
To keep the account, upgrade to the Paid plan before the plan ends. Unused
credit then carries over to future bills. Source: the AWS Free plan page,
<https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html>.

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
for updates. It would change an existing stack at once. See "Update the
server" below.

Now apply the stack policy. A new stack has no policy, so every update is
allowed on every resource. The file `infra/stack-policy.json` denies two kinds
of update on the server (`Instance`): a replacement (`Update:Replace`) and a
removal (`Update:Delete`, for example when the server is deleted or renamed in
the template). It allows all other updates. This protects the server disk and
your data from a replacement or removal that you did not mean to run. It does
not protect against deleting the whole stack, and it does not guard the other
resources.

```powershell
aws cloudformation set-stack-policy --stack-name rag --stack-policy-body file://infra/stack-policy.json
```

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
openssl rand -base64 48   # for SESSION_SECRET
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
| `SESSION_SECRET` | Signs the sign-in cookie. Use the first random value. If it changes, everyone is signed out. |
| `GOOGLE_CLIENT_ID` | From the Google OAuth client (below). |
| `GOOGLE_CLIENT_SECRET` | From the Google OAuth client (below). |
| `QDRANT_API_KEY` | The key that Qdrant asks for. Use the second random value. |
| `SUPADATA_API_KEY` | Supadata key for YouTube links. Leave empty if you do not use YouTube. |
| `SITE_ADDRESS` | The name from step 3, for example `13-48-1-2.sslip.io`. |

`compose.yaml` sets `QDRANT_URL` and `STUDY_DB_PATH` for the containers, so you
do not need them here.

### Google sign-in (do this yourself, once)

1. Open <https://console.cloud.google.com/>, make a project, then go to
   APIs & Services > OAuth consent screen. Choose **External**, fill in the
   app name and your support email, and add the scopes `openid`, `email`,
   `profile` only.
2. Add your site's domain under **Authorized domains**, and the links to
   `https://<site>/privacy` and `https://<site>/terms`.
3. APIs & Services > Credentials > Create credentials > OAuth client ID >
   **Web application**. Authorized redirect URI:
   `https://<site>/auth/callback` (add `http://localhost:8000/auth/callback`
   for local work).
4. Put the client ID and secret in `~/rag/.env` yourself. Never paste them
   into a chat or a commit.
5. Set the publishing status to **In production**. With only these three
   scopes, Google does not need to review the app.

Google may refuse a free `sslip.io` name as an authorized domain. A domain
that you own avoids this.

Caddy refuses request bodies over 11 MB, so a very large upload stops before
it reaches the app.

## 7. Start the app

```bash
cd ~/rag
docker compose up -d --build
docker compose ps
```

Open `https://<your site name>/` in a browser and sign in with Google.
Caddy can take a minute to get the certificate the first time.

If the server has data from before accounts existed, sign in once, then give
that data to your account:

```bash
docker compose exec app python -m app.claim_data you@example.com
```

The containers start again by themselves after a server restart
(`restart: unless-stopped`).

## Update the server

Use this to change the size or the SSH address (for example, when your home IP
address changes). Do not give `ImageId` here. The stack keeps its old value.
The stack policy (step 3) also blocks any update that replaces or removes the server.

The command below does not set `InstanceType`. When you leave a parameter
out, `aws cloudformation deploy` keeps the value the stack has now, so the
current size stays. To change the size, add `InstanceType=t3.micro` (or
`InstanceType=t3.small`) to the end of the `--parameter-overrides` line by
hand. Then follow the "Any other change" flow below (back up first).

Make a change set. The flag `--no-execute-changeset` makes it, but does
not run it:

```powershell
$myIp = (Invoke-RestMethod https://checkip.amazonaws.com).Trim()
aws cloudformation deploy --stack-name rag --template-file infra/rag.yaml `
  --no-execute-changeset `
  --parameter-overrides KeyName=rag-key SshCidr="$myIp/32"
```

The command prints a suggested command that holds the change set ID (a long
ARN). Do not copy it by hand. Read the newest change set with a command:

```powershell
$cs = aws cloudformation list-change-sets --stack-name rag --query "sort_by(Summaries,&CreationTime)[-1].ChangeSetId" --output text
aws cloudformation describe-change-set --stack-name rag --change-set-name $cs --query "Changes[].ResourceChange.[LogicalResourceId,Action,Replacement]" --output table
```

The change set lists only the resources that CloudFormation will change. If
there is an `Instance` row, run the change set only if `Action` is `Modify`
and `Replacement` is `False`. **Stop** in each other case:

- `Replacement` is `True`, or `Conditional` for any reason other than the one
  below. A replacement deletes the server disk and all your data.
- `Action` is `Remove`. A removed server has no `Replacement` value.

An SSH address change also shows an `Instance` row with `Replacement`
`Conditional` (seen on the real stack, 2026-12-02). The server points to the
firewall by its ID, and CloudFormation cannot check before the update that the
ID stays the same. Check why the row is there:

```powershell
aws cloudformation describe-change-set --stack-name rag --change-set-name $cs --query "Changes[].ResourceChange.{R:LogicalResourceId,D:Details[].[Target.Name,Target.RequiresRecreation,CausingEntity]}" --output json
```

You may go on only if the `Instance` row has exactly one detail,
`SecurityGroupIds` caused by `SecurityGroup.GroupId`, and every
`SecurityGroup` detail says `Never` (the firewall is changed, not re-created,
so its ID stays the same). Any other detail on the `Instance` row means stop.

If there is no `Instance` row, the server is not changed. A removed or renamed
server always shows a row with `Action` `Remove`.

If you must stop, delete the change set and ask for help.

```powershell
aws cloudformation delete-change-set --stack-name rag --change-set-name $cs
```

Now the order depends on the change.

**Your IP address changed (only `SshCidr` changes).** SSH is closed to your new
address, so you cannot back up first. This change only changes the firewall.
Run the change set first. Then back up (see "Back up the data").

```powershell
aws cloudformation execute-change-set --stack-name rag --change-set-name $cs
aws cloudformation wait stack-update-complete --stack-name rag
```

**Any other change (for example the size).** Back up first (see "Back up the
data"). Then run the change set with the same two commands.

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
d=$(date +%F-%H%M)
docker compose stop app qdrant
docker run --rm -v rag_qdrant_data:/data -v ~/backups:/backup alpine:3.20 tar -czf /backup/qdrant_data-$d.tgz -C /data .
docker run --rm -v rag_study_data:/data -v ~/backups:/backup alpine:3.20 tar -czf /backup/study_data-$d.tgz -C /data .
docker compose start qdrant app
sudo chown ubuntu:ubuntu ~/backups/*.tgz
```

The file names carry the date and time (for example
`qdrant_data-2026-12-01-1430.tgz`), so a new backup does not overwrite an
earlier one, unless you make two in the same minute. The container runs as root, so it writes
the files as root. The `chown` line gives them to `ubuntu`, so you can copy
and replace them later.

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

Choose the backup you want. The name is the date and time in the file names
(for example `2026-12-01-1430`). Type it once, in the first line below. There
is no default, so if you forget to edit it, the commands fail and nothing is
deleted. Copy the two backup files to the server (PowerShell):

```powershell
$stamp = "<YYYY-MM-DD-HHMM>"   # replace with the backup name, for example 2026-12-01-1430
ssh -i "$key" ubuntu@$ip "mkdir -p ~/backups"
scp -i "$key" "$backup\qdrant_data-$stamp.tgz" "$backup\study_data-$stamp.tgz" "ubuntu@${ip}:~/backups/"
```

Now run the restore from the same window, so it uses the same `$stamp`. The
command checks that both files are on the server and that `tar` can read each
one to the end (a cut-off copy fails here). Only then does it stop the app and
Qdrant. It empties each volume only after it checks that the matching
file exists. The `find ... -delete` part deletes everything in the volume now,
also hidden files.

```powershell
$cmd = @(
  "cd ~/rag",
  "test -f ~/backups/qdrant_data-$stamp.tgz",
  "test -f ~/backups/study_data-$stamp.tgz",
  "tar -tzf ~/backups/qdrant_data-$stamp.tgz > /dev/null",
  "tar -tzf ~/backups/study_data-$stamp.tgz > /dev/null",
  "docker compose stop app qdrant",
  "docker run --rm -v rag_qdrant_data:/data -v ~/backups:/backup alpine:3.20 sh -c 'test -f /backup/qdrant_data-$stamp.tgz && find /data -mindepth 1 -delete && tar -xzf /backup/qdrant_data-$stamp.tgz -C /data'",
  "docker run --rm -v rag_study_data:/data -v ~/backups:/backup alpine:3.20 sh -c 'test -f /backup/study_data-$stamp.tgz && find /data -mindepth 1 -delete && tar -xzf /backup/study_data-$stamp.tgz -C /data'",
  "docker compose start qdrant app"
) -join " && "
ssh -i "$key" ubuntu@$ip $cmd
```

If the restore command fails, the app and Qdrant may be stopped, and a volume
may be empty or only partly filled. Do not start the app on that data. Copy
the two archives again from your computer and run the restore command again.
It starts the app and Qdrant itself when it succeeds. Only if you give up on
the restore, run `docker compose start qdrant app` on the server. The app then
runs with whatever data is in the volumes.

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
- Anyone with a Google account can sign up. Each user has a daily AI limit
  and a source limit; the total is not capped, so set an OpenAI spend limit.
- DNS rebinding: a website link is checked, then fetched with a second DNS
  lookup, so a host that changes its answer can still reach a private address.
  IMDSv2 (step 3), the Qdrant API key (step 6), and the 11 MB body limit in
  Caddy reduce the harm.
