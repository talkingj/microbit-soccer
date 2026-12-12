# Editing the docs site

Each page is a Markdown file in `content/`. The number in the file name sets the order; the lines between `---` at the top set the title, sidebar group and web address.

Edit with the editor, or in any text editor:

    python3 scripts/edit.py

It opens at http://localhost:8790/ with the page list, the Markdown and a live preview. Cmd+S saves. Images can be dropped onto the text.

Generated parts go in as one-line markers (the editor's Insert menu lists them all):

- `{{ robot-3d }}` the 3D model
- `{{ sensor-diagram }}` the ball sensor picture
- `{{ blocks motors }}`, `{{ blocks ir-ball }}`, `{{ blocks compass }}` the block dictionary (add ` more` for the advanced blocks)
- A program is a `js` code block followed by a `python` code block; its block picture is drawn automatically.

`content/_site.md` holds the site name and the footer.

Publish with the editor's Publish button, or:

    python3 scripts/build-docs.py
    scripts/publish-public.sh --no-build
