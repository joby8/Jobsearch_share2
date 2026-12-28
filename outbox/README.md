# outbox/ — send-ready copies

Every PDF here is a **copy** of a compiled document in `cv/` or `cover_letters/`,
renamed to what a recruiter should actually receive:

```
<Your_Name>_CV_<Company>.pdf
<Your_Name>_Cover_Letter_<Company>.pdf
```

The name comes from the `- **Name:**` line in `CLAUDE.md`, which `/setup` fills in.
Underscores, no spaces: upload portals mangle spaces and some ATS reject them.

**Attach files from here. Never edit them here.** The source of truth is the `.tex`
in `cv/` / `cover_letters/`; a copy in this folder is overwritten on the next export.

The dashboard links these copies, not the sources. On every build it also creates the copy
for any **draft** that lacks one or holds a stale one. Copies of applications already sent are
linked as they are and never overwritten.

## Exporting

`/apply` does this automatically after the PDFs pass verification. By hand:

```bash
python3 tools/export_outbox.py <slug> --company "Acme Robotics"
```

where `<slug>` is the shared part of both filenames: for `cv/main_acme_data_engineer.pdf` it
is `acme_data_engineer`.

Always pass `--company`. Without it the tool guesses from the slug's first token, which is
wrong for any multi-word company ("Acme Robotics" → "Acme").

Options: `--dry-run` to preview, `--cv` / `--cover` for explicit paths, `--name` to
override the candidate name.
