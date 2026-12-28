# Contributing

Issues and pull requests are welcome.

**Before you open one:** this repo is public. Never include your own application data: no
names of employers you applied to, no mails, no CV content, no screenshots of your dashboard.
If you work in your personal copy, GitHub and `gh` may still target this public repo, so check
the "base repository" first.

What fits:

- fixes, with the failing case shown
- features that help anyone, whatever their field or country
- documentation that closes a real gap

What does not fit: personal profile data (the files here keep their `[PLACEHOLDERS]`, and CI
checks that) and job boards for a single country beyond the ones already here. Generate those
with `/add-portal` in your own copy.

The framework underneath is
[ai-job-search](https://github.com/ai-job-search-dev/ai-job-search). A bug that also exists
there is best reported there.

Before a pull request, run what CI runs:

```bash
python3 tools/lint_skills.py
python3 tools/check_framework_version.py
python3 tools/security_guards.py
python3 -m unittest discover -s tests -t .
```

and in a job-board CLI you touched: `bun run typecheck` and `bun test`.
