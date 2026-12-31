# Cloud providers

| Provider | State |
| --- | --- |
| Docker on your own host | Works, tested on a real Docker daemon |
| Local process | Works, development only |
| Google Cloud Shell | **Blocked.** Described in the code, no connection code. Needs a linked Google account. |
| Oracle Cloud Infrastructure (OCI) | **Blocked.** Described in the code, no connection code. Needs an account decision. |

No cloud account was linked and no cloud resource was created, inspected or changed while building this.

## Google Cloud Shell

It is an interactive tool, not a server. Google documents a 5 GB home directory and that the machine ends after 40 minutes
without activity ([limits](https://docs.cloud.google.com/shell/docs/quotas-limits)). Third-party guides report a 50-hour weekly
quota, 12-hour sessions and deletion of the home directory after 120 days without use
([source](https://fastero.com/blog/google-cloud-shell)); confirm in your account.

Suitable for a person's occasional workspace. Not suitable as a worker, and one shell must never be shared between users.

## OCI

Reports from 2026 say the Always Free Arm allowance was halved to 2 OCPU and 12 GB in total, and that idle instances may be
reclaimed ([report](https://dev.to/tinyvpslab/oracle-free-tier-limits-2026-the-a1-halving-15ki),
[discussion](https://news.ycombinator.com/item?id=49183750)). Sources disagree on dates and enforcement. These are secondary
sources: check the OCI console before relying on them.

The existing Wanger production server must not host this platform. If OCI is chosen, use a separate instance and network,
install Docker there and deploy the Compose stack. The Docker runtime then needs no OCI-specific code.

## Adding a backend

Implement `RuntimeBackend` in `app/runtime/base.py` (`create`, `execute`, `write_file`, `delete_file`, `export_repo`, `halt`,
`delete`, `cleanup_orphans`, `health`) and declare its limits truthfully in `capabilities()`. Provisioning must require explicit
authorization and must refuse production instances.
