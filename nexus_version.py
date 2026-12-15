"""Single authoritative NEXUS version. Build scripts and the UI read this."""
__version__ = "1.0.0"
PRODUCT = "NEXUS"
try:  # written by packaging/build.ps1; absent when running from a source checkout
    from nexus_build_info import COMMIT, DIRTY
except ImportError:
    COMMIT, DIRTY = "source-checkout", False


def full_version():
    return __version__ + ("" if COMMIT == "source-checkout" else
                          " (commit %s%s)" % (COMMIT[:10], ", dirty tree" if DIRTY else ""))
