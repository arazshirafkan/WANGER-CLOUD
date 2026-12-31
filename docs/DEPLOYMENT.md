# Deployment

Tested: the Compose stack on one Linux machine, with the full browser test against it. **Not tested:** a public deployment with TLS, or any cloud.

## Requirements

- A Linux machine with Docker and Compose **used for nothing else**. The worker's Docker access equals root there. Never use a production server.
- 2 CPUs, 4 GB memory, 20 GB disk to start. The four idle services used about 250 MB in a test; each running command adds up to its workspace limit
  (1 GB by default), and up to four run at once.

## Install

```sh
./scripts/create-env.sh          # random secrets in .env, which Git ignores
docker compose up -d --build --wait
```

It listens on `127.0.0.1:8080` only. **Create the first account immediately**: it becomes the owner, after which registration closes.

Store `WANGER_ENCRYPTION_KEYS` somewhere other than the backups.

## TLS

Production cookies require HTTPS (browsers make an exception for localhost). Put a TLS proxy in front, for example Caddy:

```
cloud.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

Set `WANGER_TRUSTED_PROXY_HOPS=2`, otherwise all visitors share one rate limit.

## Settings

`.env.example` lists the usual ones, `backend/app/config.py` all of them. Settings missing from `docker-compose.yml` have to be added there.

## Upgrade

```sh
./scripts/backup.sh
git pull
docker compose up -d --build --wait     # runs migrations first
```

To go back: check out the old version, build it, and restore the backup.

## Release checklist

- [ ] CI is green on the commit
- [ ] Backup taken **and restored once** on another machine
- [ ] `WANGER_ENVIRONMENT=production`; mock integrations off if real users would confuse them
- [ ] TLS works, HTTP redirects, `WANGER_TRUSTED_PROXY_HOPS` is right
- [ ] Encryption keys stored outside the server
- [ ] The Docker host runs nothing else
- [ ] Every opt-in (GitHub, paid agents, outbound network) is a conscious decision
- [ ] Alerts on `/readyz`, disk space and failed jobs
- [ ] Known limitations accepted; independent security review done before outside customers get access
- [ ] The owner approved the deployment
