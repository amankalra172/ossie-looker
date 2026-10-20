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

"""CLI tests."""

import os

import yaml

from conftest import FIXTURES
from ossie_looker.cli import main


def test_import_writes_yaml(tmp_path, capsys):
    out = tmp_path / "model.yaml"
    assert main(["import", "-i", os.path.join(FIXTURES, "ecommerce"), "-o", str(out),
                 "--name", "shop"]) == 0
    assert yaml.safe_load(out.read_text())["name"] == "shop"
    assert "skipped" in capsys.readouterr().err  # warnings reach stderr


def test_import_defaults_to_stdout(capsys):
    assert main(["import", "-i", os.path.join(FIXTURES, "ecommerce")]) == 0
    assert yaml.safe_load(capsys.readouterr().out)["version"] == "0.2.0.dev0"


def test_missing_directory_reports_error(tmp_path, capsys):
    assert main(["import", "-i", str(tmp_path / "nope")]) == 1
    assert capsys.readouterr().err.startswith("Error:")


def test_directory_without_lookml_reports_error(tmp_path, capsys):
    assert main(["import", "-i", str(tmp_path)]) == 1
    assert "no .lkml files" in capsys.readouterr().err
