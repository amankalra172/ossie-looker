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

import glob
import json
import os
import warnings

import pytest
import yaml
from jsonschema import Draft202012Validator

from ossie_looker import convert_looker_to_ossie

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def load_project(name="ecommerce"):
    out = {}
    for path in sorted(glob.glob(os.path.join(FIXTURES, name, "*.lkml"))):
        with open(path) as fh:
            out[os.path.basename(path)] = fh.read()
    return out


@pytest.fixture(scope="session")
def schema():
    with open(os.path.join(FIXTURES, "ossie-schema.json")) as fh:
        return json.load(fh)


@pytest.fixture(scope="session")
def converted():
    """(parsed Ossie document, [warning messages]) for the ecommerce project."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = convert_looker_to_ossie(load_project())
    return yaml.safe_load(out), [str(w.message) for w in caught]
