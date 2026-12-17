# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.  The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License.  You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied.  See the License for the
# specific language governing permissions and limitations
# under the License.

"""Convert a LookML project to an Ossie semantic model.

Pure offline conversion. Accepts the project files as a mapping of
{relative filename: LookML text}. Views become datasets, dimensions and
dimension groups become fields, measures become metrics, and explore joins
become relationships. LookML detail Ossie has no native field for (hidden,
value formats, timeframes, drill fields, explores, ...) is preserved in
`custom_extensions[LOOKER]`. Constructs with no faithful Ossie rendering are
skipped with a warning naming the entity. See README.md.

Usage (CLI):
    ossie-looker import -i lookml_project/ [-o model.yaml] [--name NAME]
"""

import re

import lkml
import yaml

from ._common import (
    ConversionError,
    DIALECT_ANSI,
    OSSIE_SQL_DIALECT,
    OSSIE_VERSION,
    UnresolvedReference,
    clean_sql,
    extension,
    rewrite_refs,
    warn,
)

# LookML dimension `type:` -> Ossie datatype. Unlisted types are `Opaque`.
_DIM_TYPES = {
    "string": "String", "number": "Decimal", "yesno": "Boolean", "tier": "String",
    "bin": "String", "zipcode": "String", "date": "Date", "date_time": "DateTime",
    "time": "DateTime", "distance": "Decimal", "duration": "Decimal",
}

# Dimension-group `type: time` storage forms that are integers, not instants.
_INT_TIME_DATATYPES = {"epoch", "yyyymmdd"}

_SIMPLE_AGGS = {"sum": "SUM", "average": "AVG", "min": "MIN", "max": "MAX"}
_METRIC_DATATYPES = {"count": "Integer", "count_distinct": "Integer",
                     "average": "Float", "median": "Float", "percentile": "Float"}

_ON_TERM_RE = re.compile(
    r"^\s*\$\{\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*\}\s*=\s*"
    r"\$\{\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*\}\s*$"
)
_FILTER_LITERAL_RE = re.compile(r"^[A-Za-z0-9_ ]+$")
_LOOKER_SPECIAL_FILTER_RE = re.compile(
    r"^(?:null|not\s+null|empty|today|yesterday|tomorrow|"
    r"(?:this|last|next|past)\s+.+|"
    r"\d+\s+(?:second|minute|hour|day|week|month|quarter|year)s?(?:\s+ago)?)$",
    re.IGNORECASE,
)


def convert_looker_to_ossie(files, model_name=None, dialect=None):
    """Convert LookML files ({relative filename: text}) to Ossie YAML.

    `model_name` overrides the Ossie model name (default: the model file's name
    when there is exactly one `*.model.lkml`, else 'looker_model'). LookML SQL is
    written in the project's database dialect, which the files do not name;
    `dialect` (e.g. 'BIGQUERY') tags expressions with it, default ANSI_SQL.
    """
    if not isinstance(files, dict) or not files:
        raise ConversionError("expected a non-empty mapping of {filename: LookML}")

    views, explores, models = {}, [], {}
    ref_notes = []
    for fname, text in sorted(files.items()):
        try:
            parsed = lkml.load(text)
        except Exception as e:  # lkml raises untyped parser errors
            raise ConversionError(f"cannot parse '{fname}': {e}")
        if not parsed:
            continue
        if fname.endswith(".model.lkml"):
            models[fname] = parsed
        for v in parsed.get("views", []):
            name = v.get("name", "")
            if name.startswith("+"):
                warn(f"view '{name[1:]}'", "refinements are not applied; "
                                          "preserved in nonportable_extensions only")
                ref_notes.append(v)
            elif name in views:
                warn(f"view '{name}'", f"defined again in '{fname}'; keeping the first")
            else:
                if "extends" in v or "extends__all" in v:
                    warn(f"view '{name}'", "extends is not resolved; "
                                              "preserved in nonportable_extensions only")
                views[name] = v
        for e in parsed.get("explores", []):
            ename = e.get("name", "")
            if ename.startswith("+"):
                warn(f"explore '{ename[1:]}'", "refinements are not applied; "
                                               "preserved in nonportable_extensions only")
                ref_notes.append(e)
            else:
                if "extends" in e or "extends__all" in e:
                    warn(f"explore '{ename}'", "extends is not resolved; "
                                               "preserved in nonportable_extensions only")
                explores.append(e)

    if not views:
        raise ConversionError("no views found in the LookML files")

    ctx = _Context(views, dialect or DIALECT_ANSI)
    datasets = [ctx.convert_view(v) for v in views.values()]
    metrics = ctx.convert_measures()
    relationships, join_notes = _convert_joins(explores, ctx)

    model = {"version": OSSIE_VERSION,
             "name": model_name or _model_name(models),
             "datasets": datasets}
    descs = [e["description"] for e in explores if e.get("description")]
    if len(descs) == 1:
        model["description"] = descs[0].strip()
    if relationships:
        model["relationships"] = relationships
    if metrics:
        model["metrics"] = metrics

    ext = {}
    if explores:
        ext["explores"] = explores
    for key in ("connection", "includes"):
        found = [m[key] for m in models.values() if key in m]
        if found:
            ext[key] = found[0] if len(found) == 1 else found
    if ref_notes:
        ext["refinements"] = ref_notes
    if ctx.skipped:
        ext["unmapped"] = ctx.skipped
    if join_notes:
        ext["unmapped_joins"] = join_notes
    if ext:
        model["nonportable_extensions"] = [extension(ext)]
    return yaml.safe_dump(model, sort_keys=False, default_flow_style=False,
                          allow_unicode=True, width=100)


def _model_name(models):
    if len(models) == 1:
        base = next(iter(models)).rsplit("/", 1)[-1]
        return re.sub(r"\.model\.lkml$", "", base) or "looker_model"
    return "looker_model"


class _Context:
    """Holds the parsed views and resolves cross-view lookups."""

    def __init__(self, views, dialect):
        self.views = views
        self.dialect = dialect
        self.skipped = []        # entities with no Ossie rendering
        self._measures = {}      # (view, name) -> measure dict
        self._metric_names = {}  # (view, name) -> Ossie metric name
        self._inlining = []      # guards `type: number` measure cycles
        self._dims = {}          # (view, name) -> dimension dict
        self._dim_sql = {}       # (view, name) -> resolved source-column SQL
        self._inlining_dims = [] # guards sibling dimension cycles
        self.pk = {}             # view -> primary-key field names
        self.fields = {}         # view -> set of emitted Ossie field names
        self.dim_types = {}      # (view, field) -> LookML dimension type
        for vname, v in views.items():
            for m in v.get("measures", []):
                self._measures[(vname, m["name"])] = m
            for d in v.get("dimensions", []):
                self._dims[(vname, d["name"])] = d
            for d in v.get("dimensions", []) + v.get("dimension_groups", []):
                self.dim_types[(vname, d["name"])] = d.get("type", "string")
        self._name_metrics()

    def _expr(self, sql):
        if self.dialect == OSSIE_SQL_DIALECT:
            return {"sql": sql}
        return {"nonportable_dialects": [{"dialect": self.dialect, "expression": sql}]}

    def _name_metrics(self):
        counts = {}
        for (_, name) in self._measures:
            counts[name] = counts.get(name, 0) + 1
        used = set()
        for (view, name) in self._measures:
            base = name if counts[name] == 1 else f"{view}_{name}"
            final = base
            suffix = 2
            while final in used:
                final = f"{base}_{suffix}"
                suffix += 1
            used.add(final)
            self._metric_names[(view, name)] = final

    # -- datasets and fields -------------------------------------------------

    def convert_view(self, v):
        vname = v["name"]
        ds = {"name": vname, "source": self._source(v)}
        fields, pk = [], []
        for d in v.get("dimensions", []):
            f = self._field(vname, d, group=False)
            if f is not None:
                fields.append(f)
            if f is not None and str(d.get("primary_key", "")).lower() == "yes":
                pk.append(d["name"])
        for d in v.get("dimension_groups", []):
            f = self._field(vname, d, group=True)
            if f is not None:
                fields.append(f)
        if pk:
            ds["primary_key"] = pk
            self.pk[vname] = pk
        if fields:
            ds["fields"] = fields
        rest = {k: val for k, val in v.items()
                if k not in ("name", "dimensions", "dimension_groups", "measures",
                             "sql_table_name")}
        if rest:
            ds["nonportable_extensions"] = [extension(rest)]
        return ds

    def _source(self, v):
        vname = v["name"]
        if "sql_table_name" in v:
            table = v["sql_table_name"].strip().replace("`", "")
            if re.search(r"\$\{|\{%|\{\{|@\{", table):
                warn(f"view '{vname}'", "sql_table_name uses substitution; "
                                       "kept as written")
            return table
        derived = v.get("derived_table")
        if derived and "sql" in derived:
            sql = clean_sql(derived["sql"])
            if re.search(r"\$\{|\{%|\{\{|@\{", sql):
                warn(f"view '{vname}'", "derived table SQL uses substitution; "
                                       "using the view name as source")
                return vname
            return sql
        if derived:
            warn(f"view '{vname}'", "native derived tables have no Ossie form; "
                                   "using the view name as source")
        return vname  # LookML defaults sql_table_name to the view name

    def _raw_field_sql(self, vname, d, group):
        if "sql" in d:
            return clean_sql(d["sql"])
        if not group and "case" in d:
            return _case_to_sql(d["case"])
        if not group and d.get("type") == "location":
            raise UnresolvedReference("type: location has no sql expression")
        if group and d.get("type") == "duration":
            raise UnresolvedReference("dimension_group type: duration has no sql expression")
        return "${TABLE}." + d["name"]

    def _resolve_field_sql(self, vname, d, group):
        name = d["name"]
        key = (vname, name)
        if not group and key in self._dim_sql:
            return self._dim_sql[key]
        if key in self._inlining_dims:
            raise UnresolvedReference(f"dimension '{vname}.{name}' refers to itself")
        self._inlining_dims.append(key)
        try:
            sql = self._raw_field_sql(vname, d, group)
            expr_sql = rewrite_refs(sql, vname, qualify_self=False, resolve=self._inline_dim)
        finally:
            self._inlining_dims.pop()
        if not group:
            self._dim_sql[key] = expr_sql
        return expr_sql

    def _inline_dim(self, view, name):
        """Inline same-view `${dimension}` references down to source-column SQL."""
        if not self._inlining_dims or self._inlining_dims[-1][0] != view:
            return None
        d = self._dims.get((view, name))
        if d is None:
            return None
        expr_sql = self._resolve_field_sql(view, d, group=False)
        if re.fullmatch(r"[A-Za-z_]\w*", expr_sql):
            return expr_sql
        return f"({expr_sql})"

    def _field(self, vname, d, group):
        name = d["name"]
        scope = f"{vname}.{name}"
        try:
            expr_sql = self._resolve_field_sql(vname, d, group)
        except UnresolvedReference as e:
            warn(scope, f"skipped: sql {e}")
            self.skipped.append({"entity": scope, "kind": "dimension_group" if group else "dimension",
                                 "reason": str(e), "definition": d})
            return None
        self.fields.setdefault(vname, set()).add(name)

        f = {"name": name, "expression": self._expr(expr_sql)}
        if d.get("description"):
            f["description"] = d["description"].strip()
        if d.get("label"):
            f["label"] = d["label"]
        datatype, is_time = _field_type(d, group)
        f["datatype"] = datatype
        if is_time is not None:
            f["dimension"] = {"is_time": is_time}
        rest = {k: val for k, val in d.items()
                if k not in ("name", "sql", "description", "label", "primary_key")}
        rest["kind"] = "dimension_group" if group else "dimension"
        f["nonportable_extensions"] = [extension(rest)]
        return f

    # -- measures -> metrics -------------------------------------------------

    def convert_measures(self):
        metrics = []
        for (vname, name), m in self._measures.items():
            scope = f"{vname}.{name}"
            try:
                expr = self._measure_sql(vname, m)
            except UnresolvedReference as e:
                warn(scope, f"skipped: {e}")
                self.skipped.append({"entity": scope, "kind": "measure",
                                     "reason": str(e), "definition": m})
                continue
            out = {"name": self._metric_names[(vname, name)], "expression": self._expr(expr)}
            if m.get("description"):
                out["description"] = m["description"].strip()
            datatype = _METRIC_DATATYPES.get(m.get("type"))
            if datatype:
                out["datatype"] = datatype
            rest = {k: val for k, val in m.items()
                    if k not in ("name", "sql", "description")}
            rest.update({"kind": "measure", "view": vname, "measure": name})
            out["nonportable_extensions"] = [extension(rest)]
            metrics.append(out)
        return metrics

    def _measure_sql(self, vname, m):
        mtype = m.get("type", "number")
        sql = clean_sql(m["sql"]) if "sql" in m else None
        if mtype == "number":
            if sql is None:
                raise UnresolvedReference("type: number measure has no sql")
            return rewrite_refs(sql, vname, qualify_self=True, resolve=self._inline)
        if mtype == "count":
            arg = self._count_arg(vname)
        elif mtype in _SIMPLE_AGGS or mtype in ("count_distinct", "median", "percentile"):
            if sql is None:
                raise UnresolvedReference(f"type: {mtype} measure has no sql")
            arg = rewrite_refs(sql, vname, qualify_self=True, resolve=self._inline)
        else:
            raise UnresolvedReference(f"type: {mtype} has no Ossie rendering")

        if mtype == "count_distinct":
            agg = f"COUNT(DISTINCT {arg})"
        elif mtype == "count":
            agg = f"COUNT({arg})"
        elif mtype == "median":
            agg = f"PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY {arg})"
        elif mtype == "percentile":
            try:
                p = float(m["percentile"]) / 100
            except (KeyError, ValueError):
                raise UnresolvedReference("percentile measure has no valid percentile")
            agg = f"PERCENTILE_CONT({p:g}) WITHIN GROUP (ORDER BY {arg})"
        else:
            agg = f"{_SIMPLE_AGGS[mtype]}({arg})"
        cond = self._filter_predicate(vname, m)
        if cond and mtype in ("median", "percentile"):
            raise UnresolvedReference("filters on a percentile measure have no Ossie rendering")
        return f"{agg} FILTER (WHERE {cond})" if cond else agg

    def _count_arg(self, vname):
        pk = self.pk.get(vname)
        return f"{vname}.{pk[0]}" if pk and len(pk) == 1 else "*"

    def _inline(self, view, name):
        """Replace a `${measure}` reference by that measure's expression."""
        m = self._measures.get((view, name))
        if m is None:
            return None
        if (view, name) in self._inlining:
            raise UnresolvedReference(f"measure '{view}.{name}' refers to itself")
        self._inlining.append((view, name))
        try:
            return "(" + self._measure_sql(view, m) + ")"
        finally:
            self._inlining.pop()

    def _filter_predicate(self, vname, m):
        pairs = []
        for item in m.get("filters__all", []) + (m.get("filters") or []):
            for entry in (item if isinstance(item, list) else [item]):
                if "field" in entry and "value" in entry:
                    pairs.append((entry["field"], entry["value"]))
                else:
                    pairs.extend(entry.items())
        terms = []
        for field, value in pairs:
            ref_view, _, fname = field.rpartition(".")
            ref_view = ref_view or vname
            val_str = str(value).strip()
            if not _FILTER_LITERAL_RE.match(val_str) or _LOOKER_SPECIAL_FILTER_RE.match(val_str):
                raise UnresolvedReference(
                    f"filter '{field}: {value}' uses a Looker filter expression")
            if self.dim_types.get((ref_view, fname)) == "yesno":
                lit = {"yes": "TRUE", "no": "FALSE"}.get(str(value).lower())
                if lit is None:
                    raise UnresolvedReference(f"yesno filter value '{value}'")
                terms.append(f"{ref_view}.{fname} = {lit}")
            else:
                terms.append(f"{ref_view}.{fname} = '{value}'")
        return " AND ".join(terms)


def _case_to_sql(case_block):
    """Compile a LookML `case:` block into a SQL `CASE WHEN ... END` expression."""
    whens = case_block.get("whens") or []
    if not whens:
        raise UnresolvedReference("case block has no when clauses")
    parts = ["CASE"]
    for w in whens:
        if "sql" not in w or "label" not in w:
            raise UnresolvedReference("case when clause missing sql or label")
        lbl = str(w["label"]).replace("'", "''")
        parts.append(f"WHEN {clean_sql(w['sql'])} THEN '{lbl}'")
    if "else" in case_block:
        els = str(case_block["else"]).replace("'", "''")
        parts.append(f"ELSE '{els}'")
    parts.append("END")
    return " ".join(parts)


def _field_type(d, group):
    """(datatype, explicit is_time or None) for a dimension / dimension group."""
    dtype = d.get("type", "string")
    if group and dtype == "time":
        storage = d.get("datatype", "timestamp")
        if storage in _INT_TIME_DATATYPES:
            return "Integer", True
        if storage == "date":
            return "Date", None
        civil = str(d.get("convert_tz", "yes")).lower() == "no"
        return ("DateTime" if civil else "DateTimeTz"), None
    if group and dtype == "duration":
        return "Integer", None
    return _DIM_TYPES.get(dtype, "Opaque"), None


# -- joins -> relationships --------------------------------------------------

def _convert_joins(explores, ctx):
    rels, seen, notes = [], {}, []
    names = set()
    for explore in explores:
        base = explore.get("view_name") or explore.get("from") or explore["name"]
        aliases = {explore["name"]: base}
        for join in explore.get("joins", []):
            aliases[join["name"]] = join.get("from") or join["name"]
        for join in explore.get("joins", []):
            scope = f"explore '{explore['name']}' join '{join['name']}'"
            result = _join_to_relationship(explore, join, base, aliases, ctx)
            if isinstance(result, str):
                warn(scope, f"skipped: {result}")
                notes.append({"explore": explore["name"], "join": join["name"],
                              "reason": result})
                continue
            key = (result["from"], result["to"],
                   tuple(result["from_columns"]), tuple(result["to_columns"]))
            if key in seen:
                continue
            name = f"{result['from']}_to_{result['to']}"
            if name in names:
                name += "_" + "_".join(result["from_columns"])
            while name in names:
                name += "_2"
            names.add(name)
            result["name"] = name
            seen[key] = result
            rels.append(result)
    return rels, notes


def _join_to_relationship(explore, join, base, aliases, ctx):
    """A relationship dict for `join`, or a string explaining why it is skipped."""
    target = aliases[join["name"]]
    relationship = join.get("relationship", "many_to_one")
    if relationship == "many_to_many":
        return "many_to_many joins have no Ossie relationship form"
    if target not in ctx.views:
        return f"joined view '{target}' is not defined in the project"

    if "foreign_key" in join:
        fk = join["foreign_key"]
        pk = ctx.pk.get(target)
        if not pk or len(pk) != 1:
            return f"foreign_key needs a single-column primary key on '{target}'"
        other_view, fk_field = fk.split(".", 1) if "." in fk else (base, fk)
        pairs = [(aliases.get(other_view, other_view), fk_field, target, pk[0])]
    elif "sql_on" in join:
        pairs = []
        for term in re.split(r"\s+AND\s+", clean_sql(join["sql_on"]), flags=re.I):
            m = _ON_TERM_RE.match(term)
            if not m:
                return "sql_on is not a conjunction of equalities between fields"
            pairs.append(tuple(m.groups()))
    else:
        return "join has neither sql_on nor foreign_key"

    sides = set()
    for lv, _, rv, _ in pairs:
        left, right = aliases.get(lv, lv), aliases.get(rv, rv)
        sides.add((left, right))
    if len(sides) != 1:
        return "sql_on mixes more than two views"
    left, right = next(iter(sides))
    if target not in (left, right) or left == right:
        return "sql_on does not relate the joined view to another view"
    # Normalise each pair so the joined view is on the right.
    other = left if right == target else right
    from_cols, to_cols = [], []
    for lv, lf, rv, rf in pairs:
        if aliases.get(rv, rv) == target:
            o_field, t_field = lf, rf
        else:
            o_field, t_field = rf, lf
        from_cols.append(o_field)
        to_cols.append(t_field)
    if other not in ctx.views:
        return f"view '{other}' is not defined in the project"
    for col in from_cols:
        if col not in ctx.fields.get(other, set()):
            return f"join references undeclared field '{other}.{col}'"
    for col in to_cols:
        if col not in ctx.fields.get(target, set()):
            return f"join references undeclared field '{target}.{col}'"

    if relationship == "one_to_many":
        frm, to, fc, tc = target, other, to_cols, from_cols
    else:  # many_to_one and one_to_one: the joined view is the one side
        frm, to, fc, tc = other, target, from_cols, to_cols
    cardinality = "OneToOne" if relationship == "one_to_one" else "ManyToOne"
    return {"name": "", "from": frm, "to": to, "from_columns": fc, "to_columns": tc,
            "cardinality": cardinality,
            "nonportable_extensions": [extension({
                "explore": explore["name"], "join": join["name"],
                "relationship": relationship,
                **{k: join[k] for k in ("type", "required_joins", "fields") if k in join},
            })]}
