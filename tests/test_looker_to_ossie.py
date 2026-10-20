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
    return item["expression"]["dialects"][0]["expression"]


def ext(item):
    (e,) = [e for e in item["custom_extensions"] if e["vendor_name"] == "LOOKER"]
    return json.loads(e["data"])


def test_output_validates_against_ossie_schema(converted, schema):
    doc, _ = converted
    assert list(Draft202012Validator(schema).iter_errors(doc)) == []


def test_model_header(converted):
    doc, _ = converted
    assert doc["version"] == "0.2.0.dev0"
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
    assert rel["from_columns"] == ["k1", "kk2"]  # underlying columns, not field names
    assert rel["to_columns"] == ["k1", "k2"]


def test_dialect_option_tags_expressions():
    out = convert_looker_to_ossie(load_project(), dialect="BIGQUERY")
    doc = yaml.safe_load(out)
    assert {e["dialect"] for ds in doc["datasets"] for f in ds["fields"]
            for e in f["expression"]["dialects"]} == {"BIGQUERY"}


def test_model_name_override():
    assert yaml.safe_load(convert_looker_to_ossie(load_project(), model_name="shop"))["name"] == "shop"


def test_view_defaults_source_to_view_name():
    out = convert_looker_to_ossie({"v.view.lkml": "view: widgets { dimension: id { } }"})
    ds = yaml.safe_load(out)["datasets"][0]
    assert ds["source"] == "widgets"
    assert ds["fields"][0]["expression"]["dialects"][0]["expression"] == "id"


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
