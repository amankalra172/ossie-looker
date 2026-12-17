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

"""LookML -> Ossie conversion tests, driven by the fixtures/ecommerce project."""

import json
import warnings

import pytest
import yaml
from jsonschema import Draft202012Validator

from conftest import load_project
from ossie_looker import ConversionError, convert_looker_to_ossie


def by_name(items):
    return {i["name"]: i for i in items}


def expr(item):
    e = item["expression"]
    return e["sql"] if "sql" in e else e["nonportable_dialects"][0]["expression"]


def ext(item):
    (e,) = [e for e in item["nonportable_extensions"] if e["vendor_name"] == "LOOKER"]
    return e["data"]


def test_output_validates_against_ossie_schema(converted, schema):
    doc, _ = converted
    assert list(Draft202012Validator(schema).iter_errors(doc)) == []


def test_model_header(converted):
    doc, _ = converted
    assert doc["version"] == "0.3.0.dev0"
    assert doc["name"] == "ecommerce"
    assert doc["description"] == "Line items with their order and customer"


def test_datasets_sources_and_keys(converted):
    ds = by_name(converted[0]["datasets"])
    assert set(ds) == {"orders", "users", "order_items"}
    assert ds["users"]["source"] == "shop.public.users"  # backticks stripped
    assert ds["order_items"]["source"].startswith("SELECT order_id")  # derived table
    assert ds["users"]["primary_key"] == ["id"]
    assert ds["order_items"]["primary_key"] == ["order_id", "line_no"]
    assert "derived_table" in ext(ds["order_items"])


def test_field_expressions_and_types(converted):
    users = by_name(by_name(converted[0]["datasets"])["users"]["fields"])
    assert expr(users["email"]) == "LOWER(email)"
    assert users["email"]["description"] == "Customer email address"
    assert ext(users["email"])["hidden"] == "yes"
    assert users["country"]["label"] == "Geography"
    assert users["is_vip"]["datatype"] == "Boolean"
    assert expr(users["is_vip"]) == "lifetime_orders > 10"
    items = by_name(by_name(converted[0]["datasets"])["order_items"]["fields"])
    assert expr(items["margin"]) == "sale_price - cost"  # ${field} -> field


def test_dimension_group_datatypes(converted):
    orders = by_name(by_name(converted[0]["datasets"])["orders"]["fields"])
    users = by_name(by_name(converted[0]["datasets"])["users"]["fields"])
    assert users["created"]["datatype"] == "DateTimeTz"  # timestamp, convert_tz default
    assert orders["created"]["datatype"] == "Date"
    assert orders["shipped"]["datatype"] == "Integer"  # epoch
    assert orders["shipped"]["dimension"] == {"is_time": True}
    assert ext(users["created"])["timeframes"] == ["raw", "date", "month", "year"]
    assert ext(users["created"])["kind"] == "dimension_group"


def test_civil_datetime_when_convert_tz_off():
    out = convert_looker_to_ossie({"v.view.lkml": """
view: v { dimension_group: t { type: time datatype: datetime convert_tz: no sql: ${TABLE}.t ;; } }
"""})
    (field,) = yaml.safe_load(out)["datasets"][0]["fields"]
    assert field["datatype"] == "DateTime"


def test_metric_expressions(converted):
    m = by_name(converted[0]["metrics"])
    assert expr(m["total_revenue"]) == "SUM(order_items.sale_price)"
    assert expr(m["avg_sale_price"]) == "AVG(order_items.sale_price)"
    assert expr(m["distinct_orders"]) == "COUNT(DISTINCT order_items.order_id)"
    assert expr(m["median_price"]) == \
        "PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY order_items.sale_price)"
    assert expr(m["p90_price"]) == \
        "PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY order_items.sale_price)"
    assert m["total_revenue"]["description"] == "Sum of sale prices"
    assert ext(m["total_revenue"])["value_format_name"] == "usd"
    assert m["distinct_orders"]["datatype"] == "Integer"


def test_filtered_measures_use_filter_clause(converted):
    m = by_name(converted[0]["metrics"])
    assert expr(m["returned_revenue"]) == \
        "SUM(order_items.sale_price) FILTER (WHERE order_items.is_returned = TRUE)"
    assert expr(m["completed_count"]) == \
        "COUNT(orders.id) FILTER (WHERE orders.status = 'complete')"


def test_number_measures_inline_referenced_measures(converted):
    m = by_name(converted[0]["metrics"])
    assert expr(m["revenue_per_user"]) == \
        "(SUM(order_items.sale_price)) / NULLIF((COUNT(users.id)), 0)"
    assert "FILTER" in expr(m["return_rate"])


def test_colliding_measure_names_are_prefixed_with_the_view(converted):
    m = by_name(converted[0]["metrics"])
    assert "count" not in m
    assert expr(m["orders_count"]) == "COUNT(orders.id)"
    assert expr(m["users_count"]) == "COUNT(users.id)"


def test_unmappable_entities_warn_and_are_preserved(converted):
    doc, messages = converted
    text = "\n".join(messages)
    for entity in ("orders.tier_label", "order_items.buyers", "order_items.sum_by_key",
                   "orders.weird_count"):
        assert entity in text
    assert not {"buyers", "sum_by_key", "weird_count"} & set(by_name(doc["metrics"]))
    skipped = {s["entity"] for s in ext(doc)["unmapped"]}
    assert {"orders.tier_label", "order_items.buyers"} <= skipped


def test_relationships(converted):
    rels = by_name(converted[0]["relationships"])
    assert set(rels) == {"order_items_to_orders", "orders_to_users"}
    r = rels["order_items_to_orders"]
    assert (r["from"], r["to"]) == ("order_items", "orders")
    assert (r["from_columns"], r["to_columns"]) == (["order_id"], ["id"])
    # the one_to_many explore and the foreign_key join normalise to the same edge
    assert (rels["orders_to_users"]["from"], rels["orders_to_users"]["to"]) == ("orders", "users")


def test_many_to_many_join_is_skipped_and_recorded(converted):
    doc, messages = converted
    assert any("many_to_many" in m for m in messages)
    assert ext(doc)["unmapped_joins"][0]["join"] == "order_items"


def test_composite_and_one_to_many_orientation():
    out = convert_looker_to_ossie({"m.model.lkml": """
view: a { sql_table_name: t.a ;; dimension: k1 { sql: ${TABLE}.k1 ;; } dimension: k2 { sql: ${TABLE}.k2 ;; } }
view: b { sql_table_name: t.b ;; dimension: k1 { sql: ${TABLE}.k1 ;; } dimension: k2 { sql: ${TABLE}.kk2 ;; } }
explore: a { join: b { sql_on: ${a.k1} = ${b.k1} AND ${a.k2} = ${b.k2} ;; relationship: one_to_many } }
"""})
    (rel,) = yaml.safe_load(out)["relationships"]
    assert (rel["from"], rel["to"]) == ("b", "a")  # many side is b
    assert rel["from_columns"] == ["k1", "k2"]  # declared Ossie field names
    assert rel["to_columns"] == ["k1", "k2"]
    assert rel["cardinality"] == "ManyToOne"


def test_dialect_option_tags_expressions():
    out = convert_looker_to_ossie(load_project(), dialect="BIGQUERY")
    doc = yaml.safe_load(out)
    assert {e["dialect"] for ds in doc["datasets"] for f in ds["fields"]
            for e in f["expression"]["nonportable_dialects"]} == {"BIGQUERY"}


def test_ossie_sql_2026_dialect_writes_top_level_sql():
    out = convert_looker_to_ossie({"v.view.lkml": "view: widgets { dimension: id { } }"},
                                  dialect="OSSIE_SQL_2026")
    ds = yaml.safe_load(out)["datasets"][0]
    assert ds["fields"][0]["expression"] == {"sql": "id"}


def test_model_name_override():
    assert yaml.safe_load(convert_looker_to_ossie(load_project(), model_name="shop"))["name"] == "shop"


def test_view_defaults_source_to_view_name():
    out = convert_looker_to_ossie({"v.view.lkml": "view: widgets { dimension: id { } }"})
    ds = yaml.safe_load(out)["datasets"][0]
    assert ds["source"] == "widgets"
    assert ds["fields"][0]["expression"]["nonportable_dialects"][0]["expression"] == "id"


def test_refinements_are_not_applied_but_recorded():
    with pytest.warns(UserWarning, match="refinements"):
        out = convert_looker_to_ossie({"v.view.lkml": """
view: w { sql_table_name: t.w ;; dimension: id { } }
view: +w { dimension: extra { } }
"""})
    doc = yaml.safe_load(out)
    assert [f["name"] for f in doc["datasets"][0]["fields"]] == ["id"]
    assert "refinements" in ext(doc)


@pytest.mark.parametrize("files, match", [
    ({}, "non-empty"),
    ({"x.lkml": "dimension: nope {"}, "cannot parse"),
    ({"m.model.lkml": 'connection: "c"'}, "no views"),
])
def test_bad_input_raises(files, match):
    with pytest.raises(ConversionError, match=match):
        convert_looker_to_ossie(files)


def test_output_is_deterministic():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert convert_looker_to_ossie(load_project()) == convert_looker_to_ossie(load_project())


def test_aliased_pk_and_join_use_declared_field_names(schema):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out = convert_looker_to_ossie({"m.model.lkml": """
view: users {
  dimension: user_id { primary_key: yes sql: ${TABLE}.id ;; }
  measure: count { type: count }
}
view: orders {
  dimension: order_id { primary_key: yes sql: ${TABLE}.id ;; }
  dimension: user_id { sql: ${TABLE}.customer_id ;; }
  measure: count { type: count }
}
explore: orders {
  join: customer {
    from: users
    relationship: one_to_one
    sql_on: ${orders.user_id} = ${customer.user_id} ;;
  }
}
"""})
    doc = yaml.safe_load(out)
    assert list(Draft202012Validator(schema).iter_errors(doc)) == []
    ds = by_name(doc["datasets"])
    assert ds["users"]["primary_key"] == ["user_id"]
    assert ds["orders"]["primary_key"] == ["order_id"]
    rel = doc["relationships"][0]
    assert rel["from_columns"] == ["user_id"]
    assert rel["to_columns"] == ["user_id"]
    assert rel["cardinality"] == "OneToOne"
    assert expr(by_name(doc["metrics"])["orders_count"]) == "COUNT(orders.order_id)"


def test_metric_name_collision_with_prefixed_name_is_disambiguated(schema):
    out = convert_looker_to_ossie({"m.model.lkml": """
view: orders {
  dimension: id { primary_key: yes }
  measure: count { type: count }
  measure: orders_count { type: count }
}
view: users {
  dimension: id { primary_key: yes }
  measure: count { type: count }
}
"""})
    doc = yaml.safe_load(out)
    assert list(Draft202012Validator(schema).iter_errors(doc)) == []
    names = [m["name"] for m in doc["metrics"]]
    assert len(names) == len(set(names)) == 3
    assert set(names) == {"orders_count", "orders_count_2", "users_count"}


def test_relative_date_filter_and_non_sql_dimensions(schema):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = convert_looker_to_ossie({"v.view.lkml": """
view: orders {
  dimension: subtotal { type: number sql: ${TABLE}.subtotal_cents / 100.0 ;; }
  dimension: gross { type: number sql: ${subtotal} * 1.19 ;; }
  dimension: bucket {
    type: string
    case: {
      when: { sql: ${TABLE}.status = 'ok' ;; label: "Done" }
      else: "Other"
    }
  }
  dimension: pin { type: location sql_latitude: ${TABLE}.lat ;; sql_longitude: ${TABLE}.lng ;; }
  dimension_group: created { type: time datatype: date sql: ${TABLE}.created_at ;; }
  dimension_group: dur { type: duration sql_start: ${TABLE}.a ;; sql_end: ${TABLE}.b ;; }
  measure: recent_rev {
    type: sum
    sql: ${subtotal} ;;
    filters: [created_date: "last 7 days"]
  }
}
"""})
    doc = yaml.safe_load(out)
    assert list(Draft202012Validator(schema).iter_errors(doc)) == []
    fields = by_name(doc["datasets"][0]["fields"])
    assert expr(fields["gross"]) == "(subtotal_cents / 100.0) * 1.19"
    assert expr(fields["bucket"]) == "CASE WHEN status = 'ok' THEN 'Done' ELSE 'Other' END"
    assert "pin" not in fields
    assert "dur" not in fields
    assert "metrics" not in doc
    msgs = "\n".join(str(w.message) for w in caught)
    assert "last 7 days" in msgs
    assert "orders.pin" in msgs
    assert "orders.dur" in msgs


def test_extends_and_explore_refinement_warn_and_preserve(schema):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = convert_looker_to_ossie({"m.model.lkml": """
view: base { dimension: a { } }
view: child { extends: [base] dimension: b { } }
explore: child { }
explore: +child { label: "Refined" }
explore: child_vip { extends: [child] }
"""})
    doc = yaml.safe_load(out)
    assert list(Draft202012Validator(schema).iter_errors(doc)) == []
    msgs = "\n".join(str(w.message) for w in caught)
    assert "view 'child'" in msgs and "extends" in msgs
    assert "explore 'child_vip'" in msgs and "extends" in msgs
    assert "explore 'child'" in msgs and "refinements" in msgs
