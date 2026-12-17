<!--
  Licensed to the Apache Software Foundation (ASF) under one
  or more contributor license agreements.  See the NOTICE file
  distributed with this work for additional information
  regarding copyright ownership.  The ASF licenses this file
  to you under the Apache License, Version 2.0 (the
  "License"); you may not use this file except in compliance
  with the License.  You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on an
  "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
  KIND, either express or implied.  See the License for the
  specific language governing permissions and limitations
  under the License.
-->

# Ossie ↔ Looker (LookML) Converter

Converts a Looker [LookML](https://cloud.google.com/looker/docs/lookml-terms-and-concepts)
project into an Apache Ossie semantic model (`0.3.0.dev0`, flat one-model-per-document format).

**Status:** LookML → Ossie import only. Ossie → LookML export is covered separately by
[apache/ossie#144](https://github.com/apache/ossie/pull/144) and is planned for this package once
the two converters are aligned.

The conversion is offline: it reads `.lkml` files and never calls the Looker API.

## Usage

```bash
pip install -e .
ossie-looker import -i path/to/lookml_project/ -o model.yaml [--name my_model] [--dialect BIGQUERY]
```

```python
from ossie_looker import convert_looker_to_ossie
ossie_yaml = convert_looker_to_ossie({"shop.model.lkml": "...", "orders.view.lkml": "..."})
```

Anything that cannot be converted is skipped with a `Warning: [entity] ...` line on stderr and
recorded under `nonportable_extensions[LOOKER]` → `unmapped` / `unmapped_joins` so nothing is lost silently.

## Mapping

| LookML | Ossie | Notes |
|--------|-------|-------|
| `*.model.lkml` name | model `name` | `--name` overrides |
| explore `description` | model `description` | only when exactly one explore has one |
| `view` | dataset | `sql_table_name` → `source` (backticks stripped); `derived_table.sql` → `source`; otherwise the view name, as LookML defaults |
| `dimension` | field | `${TABLE}.col` → `col`, `${field}` → inlined, `${view.field}` → `view.field`; `case:` → `CASE WHEN ...` |
| `dimension_group` (`type: time`) | one field named after the group | `datatype`: `date` → `Date`; `timestamp`/`datetime` → `DateTimeTz`, or `DateTime` with `convert_tz: no`; `epoch`/`yyyymmdd` → `Integer` with `is_time: true`. Timeframes are kept in the extension |
| `primary_key: yes` | dataset `primary_key` | declared field names (composite keys supported) |
| dimension `type` | `datatype` | `string`/`tier`/`bin`/`zipcode` → `String`, `number`/`distance`/`duration` → `Decimal`, `yesno` → `Boolean`, `date`, `time`/`date_time` → `Date`/`DateTime`, other → `Opaque` |
| `description`, `label` | `description`, `label` | |
| `measure` | metric | see below |
| explore `join` | relationship | equi-joins only, using declared field names and `cardinality` |
| everything else (`hidden`, `value_format*`, `drill_fields`, `tags`, `group_label`, timeframes, explores, `connection`, `include`, …) | `nonportable_extensions[LOOKER]` | structured object in `data` |

### Measures

| `type` | Ossie expression |
|--------|------------------|
| `sum`, `average`, `min`, `max` | `SUM/AVG/MIN/MAX(view.field)` |
| `count` | `COUNT(view.pk)` (single-column primary key) else `COUNT(*)` |
| `count_distinct` | `COUNT(DISTINCT …)` |
| `median`, `percentile` | `PERCENTILE_CONT(p) WITHIN GROUP (ORDER BY …)` |
| `number` | the `sql`, with `${measure}` references inlined |

Measures with simple `filters: [dim: "value"]` become `AGG(...) FILTER (WHERE view.dim = 'value')`
(`yesno` dimensions compare to `TRUE`/`FALSE`). Metric names are the measure name, or
`<view>_<measure>` when the name is used in more than one view.

### Joins

A join becomes a relationship when `sql_on` is a conjunction of `${a.x} = ${b.y}` equalities, or when
`foreign_key` is used with a single-column primary key. `many_to_one` / `one_to_one` put the joined
view on the *to* side; `one_to_many` reverses it. Columns use the declared dataset field names.
Equivalent joins repeated across explores are merged.

## Limitations

- **SQL dialect.** LookML `sql:` is written in the project's database dialect, which the files do not
  name. Expressions are tagged `ANSI_SQL` unless `--dialect` is given.
- **Skipped with a warning:** Liquid (`{% %}`, `{{ }}`) and `@{constant}` in `sql:`; `sum_distinct`,
  `average_distinct`, `list`, `date`, `string`, `yesno` measures; measures with Looker filter
  expressions (`">5"`, `"-a,b"`, `"last 7 days"`); filters on percentile measures; `many_to_many`,
  non-equi and multi-view `sql_on` joins; native derived tables (the view name is used as source).
- **Refinements** (`view: +name`) are recorded but not applied; `extends` is recorded, not resolved.
- **Aliased joins** (`from:`) resolve to the underlying view; the alias is kept in the extension.
- **Dimension groups** map to a single field; Looker's generated `<group>_<timeframe>` fields are not
  expanded.
- `type: number` dimensions map to `Decimal` since LookML does not distinguish integers.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e . pytest jsonschema
.venv/bin/python -m pytest
```

Tests validate the converted fixture against `tests/fixtures/ossie-schema.json` (a copy of
`core-spec/ossie-schema.json`; refresh it when the spec changes).
