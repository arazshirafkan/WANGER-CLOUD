"""Cloud backends that are described but not connected.

They have no provisioning code. Linking an account creates external resources and possibly cost, so it
needs explicit authorization first. Every operation raises instead of pretending.
"""

from app.runtime.base import RuntimeCapabilities, RuntimeNotAvailable


class DeclaredRuntime:
    def __init__(self, capabilities: RuntimeCapabilities):
        self._capabilities = capabilities

    def capabilities(self) -> RuntimeCapabilities:
        return self._capabilities

    def health(self) -> tuple[bool, str]:
        return False, self._capabilities.blocked_reason

    def _refuse(self, *_args, **_kwargs):
        raise RuntimeNotAvailable(self._capabilities.blocked_reason)

    create = delete = halt = execute = write_file = delete_file = export_repo = _refuse

    def cleanup_orphans(self) -> int:
        return 0


GOOGLE_CLOUD_SHELL = DeclaredRuntime(
    RuntimeCapabilities(
        id="google-cloud-shell",
        name="Google Cloud Shell",
        status="blocked",
        operations=(),
        isolation="One virtual machine per Google user, managed by Google",
        authentication="Google OAuth with the account owner's consent",
        resource_limits="A small shared-core machine. Size cannot be guaranteed.",
        persistence="5 GB home directory only. The machine itself is temporary.",
        network="Outbound internet. No stable inbound address.",
        idle_timeout="Sessions end after inactivity and have a maximum length. Not an always-on worker.",
        pricing="No charge for Cloud Shell itself. Other Google Cloud resources used from it are billed.",
        free_tier="Weekly usage quota applies. See docs/CLOUD_PROVIDERS.md.",
        security_notes="The shell holds the user's own Google Cloud permissions. Never share one.",
        blocked_reason="Needs a Google account linked with the owner's explicit authorization.",
    )
)

OCI_COMPUTE = DeclaredRuntime(
    RuntimeCapabilities(
        id="oci-compute",
        name="Oracle Cloud Infrastructure",
        status="blocked",
        operations=(),
        isolation="A dedicated instance running the Docker runtime, separate from production",
        authentication="OCI API signing key or instance principal",
        resource_limits="Depends on the instance shape",
        persistence="Boot and block volumes persist until deleted",
        network="Controlled by the virtual cloud network. Must not share the production network.",
        idle_timeout="Oracle may reclaim idle Always Free instances",
        pricing="Always Free shapes are limited. Anything beyond them is billed on paid accounts.",
        free_tier="Limits change. See docs/CLOUD_PROVIDERS.md and check the OCI console.",
        security_notes="Existing production instances are protected and must not be used.",
        blocked_reason="Needs an OCI account decision and a separate non-production instance.",
    )
)
