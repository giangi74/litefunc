from html import escape

from litefunc import Response

PAGE = """<!DOCTYPE html>
<html lang="@@template.form.lang@@">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>@@template.form.title@@</title>
</head>
<body>
%s
</body>
</html>
"""
FORM = """<h1>@@template.form.title@@</h1>
<form method="post">
  <p><label>@@template.form.name@@<br><input name="name" autocomplete="name" required></label></p>
  <p><label>@@template.form.message@@<br><textarea name="message" rows="5" required></textarea></label></p>
  <button>@@template.form.send@@</button>
</form>"""


def handler(event, context):
    if event.method == "GET":
        return Response(PAGE % FORM, "text/html")
    name, message = event.param("name"), event.param("message")
    context.log.info("@@template.form.log@@", name)
    # escape: what comes from outside must not become part of the page
    return Response(PAGE % f"<h1>@@template.form.thanks@@, {escape(name)}</h1>\n<p>{escape(message)}</p>", "text/html")
