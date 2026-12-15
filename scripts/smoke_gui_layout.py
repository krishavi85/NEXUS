"""Real Tk GUI layout acceptance, run on a desktop or with xvfb-run.

Checks mapped/visible widgets against the actual application client rectangle.
The original test falsely passed the footer when status_bottom=1 (unmapped).
"""
import argparse
import json
import sys
import tempfile
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from supervisor_gui import Dashboard


def bounds(widget):
    return {
        "mapped": bool(widget.winfo_ismapped()),
        "x": widget.winfo_rootx(),
        "y": widget.winfo_rooty(),
        "width": widget.winfo_width(),
        "height": widget.winfo_height(),
    }


def measure(root, app, label):
    root.update_idletasks()
    root.update()
    root.update_idletasks()
    root.update()
    client = bounds(root)
    activity = bounds(app.output)
    footer = bounds(app.footer)
    status = bounds(app.status)
    right = client["x"] + client["width"]
    bottom = client["y"] + client["height"]
    buttons = [bounds(button) for button in app.action_buttons]
    checks = {
        "window_visible": client["mapped"] and client["width"] >= 820,
        "activity_visible": (activity["mapped"] and activity["height"] >= 65 and
                             activity["y"] >= client["y"] and
                             activity["y"] + activity["height"] <= bottom + 2),
        "footer_visible": (footer["mapped"] and status["mapped"] and
                           footer["height"] >= 20 and status["height"] >= 12 and
                           status["y"] >= client["y"] and
                           status["y"] + status["height"] <= bottom + 2),
        "buttons_visible": (len(buttons) == 11 and all(
            b["mapped"] and b["width"] > 40 and
            client["x"] <= b["x"] and b["x"] + b["width"] <= right + 2 and
            client["y"] <= b["y"] and b["y"] + b["height"] <= bottom + 2
            for b in buttons)),
    }
    return {
        "case": label,
        "client": {"width": client["width"], "height": client["height"]},
        "screen": {"width": root.winfo_screenwidth(),
                   "height": root.winfo_screenheight()},
        "activity_panel_height": activity["height"],
        "status_bottom": status["y"] + status["height"],
        "client_bottom": bottom,
        "buttons_checked": len(buttons),
        "checks": checks,
        "passed": all(checks.values()),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--default-only", action="store_true",
                        help="Only test the initial launch, not compact resize")
    args = parser.parse_args(argv)
    app = root = None
    try:
        with tempfile.TemporaryDirectory(prefix="bridge-gui-layout-") as temp:
            root = tk.Tk()
            app = Dashboard(root, Path(temp) / "projects.json",
                            Path(temp) / "state.sqlite3")
            results = [measure(root, app, "default-window")]
            if not args.default_only:
                root.state("normal")
                root.geometry("820x600+0+0")
                results.append(measure(root, app, "compact-820x600"))
                if root.winfo_screenwidth() >= 1050 and root.winfo_screenheight() >= 760:
                    root.geometry("1050x700+0+0")
                    results.append(measure(root, app, "medium-1050x700"))
            success = all(entry["passed"] for entry in results)
            print(json.dumps({"result": "LIVE_GUI_LAYOUT_OK" if success else
                              "LIVE_GUI_LAYOUT_FAILED",
                              "cases": results}, indent=2))
            return 0 if success else 1
    except Exception as exc:
        print("LIVE_GUI_LAYOUT_FAILED: " + type(exc).__name__ + ": " + str(exc)[:350],
              file=sys.stderr)
        return 1
    finally:
        if app is not None:
            app.stop.set()
            app.store.close()
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
