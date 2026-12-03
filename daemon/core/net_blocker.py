"""
Network-level blocker — Cold-Turkey-style hosts-file enforcement.

When Strict Mode is on, blocked domains are redirected to 127.0.0.1 in the
Windows hosts file.  This blocks them in EVERY browser (Chrome, Edge,
Firefox, ...) and survives extension removal — the same mechanism paid
blockers like Cold Turkey use.

Writing to the hosts file requires Administrator rights; when the backend
is not elevated, `available` is False and callers fall back to the
extension + window-title enforcement layers.
"""

import ctypes
import subprocess

HOSTS_PATH = r"C:\Windows\System32\drivers\etc\hosts"
MARK_START = "# >>> IFDMS BLOCK START — managed automatically, do not edit >>>"
MARK_END   = "# <<< IFDMS BLOCK END <<<"


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class HostsBlocker:
    def __init__(self):
        self.available = is_admin()
        self._applied: set | None = None   # None = unknown (nothing written this run)

    def apply(self, domains: list) -> bool:
        """Rewrite the IFDMS section of the hosts file to block exactly
        `domains`.  Pass an empty list to remove all IFDMS entries.
        Returns True on success.
        """
        wanted = {d.strip().lower().removeprefix("www.")
                  for d in domains if d and d.strip()}
        if self._applied == wanted:
            return True                     # no change — skip the file write
        if not self.available and wanted:
            return False

        try:
            with open(HOSTS_PATH, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except OSError:
            self.available = False
            return False

        has_section = MARK_START in content and MARK_END in content
        if not wanted and not has_section:
            self._applied = set()           # nothing to clear — avoid a pointless write
            return True

        # Strip any previous IFDMS section
        if has_section:
            start = content.find(MARK_START)
            end   = content.find(MARK_END)
            content = (content[:start].rstrip("\n") + "\n"
                       + content[end + len(MARK_END):].lstrip("\n"))

        if wanted:
            lines = [MARK_START]
            for d in sorted(wanted):
                lines.append(f"127.0.0.1 {d}")
                lines.append(f"127.0.0.1 www.{d}")
            lines.append(MARK_END)
            content = content.rstrip("\n") + "\n\n" + "\n".join(lines) + "\n"

        try:
            with open(HOSTS_PATH, "w", encoding="utf-8") as f:
                f.write(content)
        except OSError:
            self.available = False
            return False

        self._applied = wanted
        self._flush_dns()
        return True

    def clear(self) -> bool:
        """Remove all IFDMS entries from the hosts file."""
        return self.apply([])

    @staticmethod
    def _flush_dns():
        try:
            subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=10)
        except Exception:
            pass
