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

view: orders {
  sql_table_name: shop.public.orders ;;

  dimension: id {
    primary_key: yes
    type: number
    sql: ${TABLE}.id ;;
  }

  dimension: user_id {
    type: number
    sql: ${TABLE}.user_id ;;
  }

  dimension: status {
    type: string
    sql: ${TABLE}.status ;;
  }

  dimension_group: created {
    type: time
    timeframes: [date, week]
    datatype: date
    sql: ${TABLE}.created_date ;;
  }

  dimension_group: shipped {
    type: time
    datatype: epoch
    convert_tz: no
    sql: ${TABLE}.shipped_epoch ;;
  }

  dimension: tier_label {
    type: string
    sql: {% if _user_attributes['region'] == 'EU' %} 'eu' {% else %} 'other' {% endif %} ;;
  }

  measure: count {
    type: count
  }

  measure: completed_count {
    type: count
    filters: [status: "complete"]
  }

  measure: weird_count {
    type: count
    filters: [status: "-cancelled,returned"]
  }
}
