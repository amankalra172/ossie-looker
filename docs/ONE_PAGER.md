# Looker to Apache Ossie Converter: One-Pager

October 20, 2026 · Repo: https://github.com/amankalra172/ossie-looker

## The short version

`ossie-looker` is a working prototype that converts a Looker LookML project into an
Apache Ossie semantic model. Apache Ossie (formerly Open Semantic Interchange) is a new
open standard, in the Apache Incubator since June 2026, for sharing metrics, dimensions
and relationships between BI tools and AI agents. No LookML-to-Ossie converter existed,
so this fills the import side. It converts a test project end to end and passes 26
automated tests, but it has not yet run on a real Looker project.

## What we did

1. **Learned how Ossie works.** Connectors are called converters. They are file-based, one
   per vendor, and translate to and from a neutral hub format. Vendor detail that the core
   spec cannot express goes into `custom_extensions`.
2. **Checked for prior work.** An open pull request (apache/ossie #144) already converts
   Ossie to LookML, but only that direction and inside the BigQuery package. Nobody has built
   LookML to Ossie, and no issue exists for it.
3. **Found the contribution rules.** The main Ossie repo no longer accepts new converters.
   They go in a separate repo, `apache/ossie-converters`, and are discussed on the dev
   mailing list first.
4. **Chose the scope.** A standalone Looker converter, import first, because import is the
   direction our internal bridge needs. It targets the current flat spec format so it
   survives upcoming spec changes.
5. **Built the prototype** and drafted the dev-list email.

## What we built

A small Python package and command-line tool that reads `.lkml` files offline (no Looker
login or API calls) and writes one Ossie YAML model:

```
ossie-looker import -i <lookml_folder> -o model.yaml
```

| LookML | Becomes in Ossie |
| --- | --- |
| View | Dataset (table or derived-table SQL as the source) |
| Dimension, dimension group | Field, with date and time types mapped correctly |
| Primary key | Dataset primary key, including composite keys |
| Measure | Metric: sum, average, count, count distinct, median, percentile, filtered measures |
| Explore join | Relationship, with the many and one sides set from the join type |
| Hidden, value formats, drill fields, explores | Kept in `custom_extensions` under `LOOKER`, not lost |

What it cannot convert, it skips with a named warning and records in the output. That
covers Liquid templating, `sum_distinct` and `list` measures, Looker filter expressions such
as `">5"`, and many-to-many joins.

## Status and limits

- **Tested:** 26 automated tests on a purpose-built e-commerce LookML project. The output
  validates against Ossie's official JSON schema with zero errors.
- **Not yet done:** a run on a real Looker project, Apache's license check, and a run on
  Python 3.10+, which the Ossie project's CI uses (we tested on 3.9).
- **Import only.** Ossie to LookML export is not built here. The open pull request covers it,
  and we plan to align with it.
- **SQL dialect:** LookML does not name its database, so expressions are tagged generic
  `ANSI_SQL` unless you pass `--dialect`.
- **Moving target:** Ossie is a draft spec (0.2.0.dev0), and an open proposal (#617) may
  change how vendors are registered.
- **Upstream:** nothing has been sent to the Apache project yet.

## Next steps with the team

The fastest way to know whether this works is to run it on projects the team already owns.
The tool runs offline on a copy of the LookML files, so it needs no Looker credentials.

1. **Pick 2 to 3 real Looker projects** of different complexity: one simple, one with derived
   tables, one with Liquid or `extends`. Ask each owner for a copy of the `.lkml` files.
2. **Run the converter and collect the warnings.** Count which skipped constructs appear most.
   That list decides what we build next.
3. **Review the output with a Looker modeler.** Check that metric names, data types and join
   directions match what they would expect.
4. **Agree the bridge.** LookML already lives in Git, so the simplest route is to point the
   converter at the repository. A live Looker API connection can come later.
5. **Contribute upstream.** Send the prepared email to the Ossie dev list with the results,
   then open a pull request once the `ossie-converters` repo is ready.
6. **Add Ossie to LookML export**, aligned with the open pull request, so models can
   round-trip.
