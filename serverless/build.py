"""Package the existing Vite output and menu without importing the SQL stack."""
import ast
import json
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1])
if sys.argv[2] == "api":
    tree = ast.parse((root / "backend/seed.py").read_text())
    menu = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                and getattr(n.targets[0], "id", None) == "MENU_ITEMS")
    for item in menu.elts:
        for i, value in enumerate(item.values):
            if isinstance(value, ast.Call) and value.func.id == "Decimal":
                item.values[i] = value.args[0]
    rows = [dict(row, id=i) for i, row in enumerate(ast.literal_eval(menu), 1)]
    (out / "menu.json").write_text(json.dumps(rows, ensure_ascii=False))
else:
    dist = root / "frontend/dist"
    html = (dist / "index.html").read_text()
    for path in (dist / "assets").iterdir():
        url = re.escape("/assets/" + path.name)
        if path.suffix == ".js":
            js = path.read_text().replace("</script", r"<\/script")
            html = re.sub(f'<script [^>]*src="{url}"></script>',
                          lambda _: f'<script type="module">{js}</script>', html)
        elif path.suffix == ".css":
            html = re.sub(f'<link [^>]*href="{url}"[^>]*>',
                          lambda _: f"<style>{path.read_text()}</style>", html)
    if 'src="/assets/' in html or 'href="/assets/' in html:
        raise ValueError("Unexpected Vite output")
    (out / "index.html").write_text(html)
