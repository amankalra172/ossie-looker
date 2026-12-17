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

"""Shared helpers for the LookML -> Ossie converter."""

import json
import re
import warnings

OSSIE_VERSION = "0.3.0.dev0"
VENDOR = "LOOKER"
DIALECT_ANSI = "ANSI_SQL"
OSSIE_SQL_DIALECT = "OSSIE_SQL_2026"


class ConversionError(Exception):
    """Raised when the input cannot be converted at all (bad LookML, no views)."""


def warn(scope, msg):
    warnings.warn(f"[{scope}] {msg}")


def extension(data):
    """A `nonportable_extensions` entry carrying `data` for the LOOKER vendor."""
    return {"vendor_name": VENDOR, "data": json.loads(json.dumps(data, sort_keys=True, allow_nan=False))}


def clean_sql(sql):
    """Trim a LookML `sql:` body and fold line breaks into single spaces."""
    return re.sub(r"\s*\n\s*", " ", sql.strip())


# `${...}` references, plus the Liquid / constant syntax no static converter can
# resolve: `{% ... %}`, `{{ ... }}` and `@{constant}`.
_REF_RE = re.compile(r"\$\{([^}]*)\}")
_DYNAMIC_RE = re.compile(r"\{%|\{\{|@\{")


class UnresolvedReference(Exception):
    """A `sql:` body uses syntax with no static Ossie rendering."""


def rewrite_refs(sql, view, qualify_self, resolve=None):
    """Rewrite LookML `${...}` references in `sql` into Ossie field references.

    `${TABLE}.col` becomes `col` (or `view.col` when `qualify_self`, i.e. for
    model-level metrics), `${field}` a reference to a field of `view`, and
    `${other.field}` a `other.field` reference. `resolve(view, name)` may return
    replacement SQL for a reference (used to inline `type: number` measures);
    returning None keeps the default rendering. Raises UnresolvedReference for
    Liquid, constants and special suffixes such as `${view.field._in_query}`.
    """
    if _DYNAMIC_RE.search(sql):
        raise UnresolvedReference("uses Liquid or a constant")
    prefix = f"{view}." if qualify_self else ""
    sql = re.sub(r"\$\{\s*TABLE\s*\}\.", prefix, sql)

    def sub(m):
        parts = [p.strip() for p in m.group(1).split(".")]
        if parts == ["TABLE"] or len(parts) > 2 or not all(parts):
            raise UnresolvedReference(f"cannot resolve '{m.group(0)}'")
        if parts[-1].startswith("_") or parts[-1].upper() in ("SQL_TABLE_NAME", "SQL"):
            raise UnresolvedReference(f"cannot resolve '{m.group(0)}'")
        ref_view, name = (view, parts[0]) if len(parts) == 1 else (parts[0], parts[1])
        if resolve is not None:
            inlined = resolve(ref_view, name)
            if inlined is not None:
                return inlined
        if ref_view == view and not qualify_self:
            return name
        return f"{ref_view}.{name}"

    return _REF_RE.sub(sub, sql)
