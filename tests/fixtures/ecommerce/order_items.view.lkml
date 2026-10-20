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

view: order_items {
  derived_table: {
    sql: SELECT order_id, line_no, sale_price, cost, is_returned FROM shop.public.order_items WHERE deleted = FALSE ;;
  }

  dimension: order_id {
    primary_key: yes
    type: number
    sql: ${TABLE}.order_id ;;
  }

  dimension: line_no {
    primary_key: yes
    type: number
    sql: ${TABLE}.line_no ;;
  }

  dimension: sale_price {
    type: number
    sql: ${TABLE}.sale_price ;;
  }

  dimension: cost {
    type: number
    sql: ${TABLE}.cost ;;
  }

  dimension: margin {
    type: number
    sql: ${sale_price} - ${cost} ;;
  }

  dimension: is_returned {
    type: yesno
    sql: ${TABLE}.is_returned ;;
  }

  measure: total_revenue {
    type: sum
    sql: ${sale_price} ;;
    value_format_name: usd
    description: "Sum of sale prices"
  }

  measure: avg_sale_price {
    type: average
    sql: ${sale_price} ;;
  }

  measure: returned_revenue {
    type: sum
    sql: ${sale_price} ;;
    filters: [is_returned: "yes"]
  }

  measure: distinct_orders {
    type: count_distinct
    sql: ${order_id} ;;
  }

  measure: median_price {
    type: median
    sql: ${sale_price} ;;
  }

  measure: p90_price {
    type: percentile
    percentile: 90
    sql: ${sale_price} ;;
  }

  measure: return_rate {
    type: number
    sql: ${returned_revenue} / NULLIF(${total_revenue}, 0) ;;
  }

  measure: revenue_per_user {
    type: number
    sql: ${total_revenue} / NULLIF(${users.count}, 0) ;;
  }

  measure: buyers {
    type: list
    list_field: order_id
  }

  measure: sum_by_key {
    type: sum_distinct
    sql_distinct_key: ${order_id} ;;
    sql: ${sale_price} ;;
  }
}
