"""Readable, read-only HTML for the contents of one saved drawing."""

from html import escape


def _text(value) -> str:
    return escape(str(value), quote=True) if value is not None else ""


def _readable_text(element: dict) -> str:
    for field in ("originalText", "text"):
        value = element.get(field)
        if isinstance(value, str) and value:
            return value
    return ""


def _position(element: dict) -> str:
    coordinates = element.get("x"), element.get("y")
    if not all(isinstance(value, (int, float)) for value in coordinates):
        return ""
    return f"{coordinates[0]:g}, {coordinates[1]:g}"


def _spatial_order(element: dict) -> tuple:
    coordinates = element.get("y"), element.get("x")
    return tuple(value if isinstance(value, (int, float)) else 0 for value in coordinates)


def _element_detail(element: dict, describe_id) -> str:
    relationships = []
    for field, label in (("containerId", "Inside"), ("frameId", "Frame")):
        if isinstance(element.get(field), str):
            relationships.append(f"{label} {describe_id(element[field])}")
    for field, label in (("startBinding", "Starts at"), ("endBinding", "Ends at")):
        binding = element.get(field)
        if isinstance(binding, dict) and isinstance(binding.get("elementId"), str):
            relationships.append(f"{label} {describe_id(binding['elementId'])}")
    bound_elements = element.get("boundElements")
    if isinstance(bound_elements, list):
        bound = [item["id"] for item in bound_elements
                 if isinstance(item, dict) and isinstance(item.get("id"), str)]
        if bound:
            relationships.append("Bound elements " + ", ".join(describe_id(ident) for ident in bound))
    group_ids = element.get("groupIds")
    if isinstance(group_ids, list):
        groups = [item for item in group_ids if isinstance(item, str)]
        if groups:
            relationships.append("Groups " + ", ".join(groups))
    points = element.get("points")
    if element.get("type") in ("arrow", "line") and isinstance(points, list) and points:
        origin, endpoint = points[0], points[-1]
        if (isinstance(origin, list) and isinstance(endpoint, list)
                and len(origin) == len(endpoint) == 2
                and all(isinstance(value, (int, float)) for value in origin + endpoint)):
            relationships.append(f"Path offsets ({origin[0]:g}, {origin[1]:g}) → ({endpoint[0]:g}, {endpoint[1]:g})")
    details = [f"<li>{_text(item)}</li>" for item in relationships]
    if isinstance(element.get("link"), str) and element["link"]:
        details.append(f"<li>Link <code>{_text(element['link'])}</code></li>")
    if isinstance(element.get("fileId"), str) and element["fileId"]:
        details.append(f"<li>Image file <code>{_text(element['fileId'])}</code></li>")
    return "<ul>" + "".join(details) + "</ul>" if details else ""


def render_drawing(snapshot: dict, editor_href: str, data_href: str, image_href) -> str:
    title = snapshot.get("title") or "Untitled drawing"
    scene = snapshot["scene"]
    elements = [element for element in scene["elements"] if not element.get("isDeleted")]
    ids = {element["id"]: element for element in elements if isinstance(element.get("id"), str)}
    labels = {ident: _readable_text(element) for ident, element in ids.items()}
    for element in elements:
        container = element.get("containerId")
        text = _readable_text(element)
        if isinstance(container, str) and text and not labels.get(container):
            labels[container] = text

    def describe_id(ident: str) -> str:
        element = ids.get(ident, {})
        label = labels.get(ident) or element.get("name")
        return f"{label} ({ident})" if label else ident

    canvas_text = []
    for element in sorted(elements, key=_spatial_order):
        text = _readable_text(element)
        if not text:
            continue
        ident = element.get("id", "")
        location = [value for value in (ident, _position(element)) if value]
        frame = element.get("frameId")
        container = element.get("containerId")
        if not frame and isinstance(container, str):
            frame = ids.get(container, {}).get("frameId")
        if isinstance(frame, str):
            location.append(f"Frame {describe_id(frame)}")
        canvas_text.append(
            f"<li><p class='preserve'>{_text(text)}</p><small>{_text(' · '.join(location))}</small></li>"
        )

    inventory = []
    for element in elements:
        width, height = element.get("width"), element.get("height")
        dimensions = f"{width:g} × {height:g}" if all(isinstance(value, (int, float)) for value in (width, height)) else ""
        details = _element_detail(element, describe_id)
        kind = element.get("type") or "element"
        ident = element.get("id") or ""
        description = labels.get(ident) or element.get("name") or ""
        # Read the text element itself in Canvas text. Include shape and frame labels here.
        label = f"<p class='preserve'>{_text(description)}</p>" if kind != "text" and description else ""
        inventory.append(
            f"<tr><th scope='row'>{_text(kind)}<br><code>{_text(ident)}</code>{label}</th>"
            f"<td>{_text(_position(element))}<br>{_text(dimensions)}</td><td>{details}</td></tr>"
        )

    images = []
    for file_id, file in snapshot.get("files", {}).items():
        href = _text(image_href(file_id))
        images.append(
            f"<figure><a href='{href}'><img src='{href}' loading='lazy' alt='Embedded image {_text(file_id)}'></a>"
            f"<figcaption><a href='{href}'>Image {_text(file_id)}</a> · {_text(file.get('mimeType'))}</figcaption></figure>"
        )

    scene_kind = snapshot.get("sceneKind")
    scene_title = snapshot.get("sceneTitle")
    scene_name = {"checkpoint": "Checkpoint", "saved-draft": "Saved draft"}.get(scene_kind)
    subtitle = f"<p>{_text(scene_name)} · {_text(scene_title)}</p>" if scene_name and scene_title else ""
    scene_notes = snapshot.get("sceneNotes")
    notes = f"<section><h2>Drawing notes</h2><p class='preserve'>{_text(scene_notes)}</p></section>" if scene_notes else ""
    text_section = "<ol>" + "".join(canvas_text) + "</ol>" if canvas_text else "<p>This drawing has no text elements.</p>"
    structure_section = ("<table><thead><tr><th>Element</th><th>Position and size</th><th>Connections and links</th></tr></thead>"
                         "<tbody>" + "".join(inventory) + "</tbody></table>") if inventory else "<p>This drawing has no elements.</p>"
    images_section = "<section><h2>Embedded images</h2>" + "".join(images) + "</section>" if images else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_text(title)} · Excalidraw</title>
<link rel="alternate" type="application/json" title="Full drawing data" href="{_text(data_href)}">
<style>
  :root {{ color-scheme: light dark; font: 1rem/1.55 system-ui, sans-serif }}
  body {{ max-width: 66rem; margin: 2.5rem auto; padding: 0 1.25rem; overflow-wrap: anywhere }}
  h1 {{ line-height: 1.15; margin: .6rem 0 }}
  h2 {{ font-size: 1.2rem; margin-top: 2rem }}
  nav {{ display: flex; flex-wrap: wrap; gap: 1rem }}
  ol {{ padding-left: 1.5rem }}
  li p, th p {{ margin: .25rem 0 }}
  ol li {{ margin: .7rem 0 }}
  small, figcaption {{ opacity: .8 }}
  .preserve {{ white-space: pre-wrap }}
  table {{ border-collapse: collapse; width: 100%; font-size: .85rem }}
  th, td {{ text-align: left; vertical-align: top; padding: .4rem .65rem; border-bottom: 1px solid GrayText }}
  td ul {{ margin: 0; padding-left: 1.1rem }}
  figure {{ margin: 1rem 0 }}
  img {{ display: block; max-width: min(100%, 48rem); max-height: 35rem; object-fit: contain }}
</style>
</head>
<body><main>
<h1>{_text(title)}</h1>
{subtitle}
<nav aria-label="Drawing actions"><a href="{_text(editor_href)}">Open in Excalidraw</a><a href="{_text(data_href)}">Full drawing data (JSON)</a></nav>
{notes}
<section><h2>Canvas text</h2>{text_section}</section>
{images_section}
<section><h2>Diagram elements</h2>{structure_section}</section>
</main></body></html>
"""
