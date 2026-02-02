from pathlib import Path

root = Path("static")
for path in root.glob("*.html"):
    text = path.read_text()
    if "trading-agent.html" in text or "data-tab=\"trading-agent\"" in text:
        continue
    key = "        <a class=\"menu-item\" data-tab=\"self-learning\" href=\"/static/trading-agent-self-learning.html\">Self-Learning</a>\n"
    insert = "        <a class=\"menu-item\" data-tab=\"trading-agent\" href=\"/static/trading-agent.html\">Trading Agent</a>\n" + key
    if key in text:
        path.write_text(text.replace(key, insert, 1))
        print("updated", path)
    else:
        nav_close = "</nav>"
        if nav_close in text:
            path.write_text(text.replace(nav_close, insert + nav_close, 1))
            print("updated-navclose", path)
        else:
            print("skipped", path)
