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

"""Command-line interface for the LookML -> Ossie converter.

    ossie-looker import -i lookml_project/ [-o model.yaml] [--name my_model] [--dialect BIGQUERY]

`import` reads every `*.lkml` file under the project directory and writes one
Ossie semantic model. With no `-o` the YAML goes to stdout. Conversions that
drop information emit warnings to stderr.
"""

import argparse
import os
import sys
import warnings

from ._common import ConversionError
from .looker_to_ossie import convert_looker_to_ossie


def _build_parser():
    parser = argparse.ArgumentParser(prog="ossie-looker", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command")
    sub.required = True
    imp = sub.add_parser("import", help="LookML project directory -> Ossie semantic model YAML")
    imp.add_argument("-i", "--input", required=True, help="LookML project directory")
    imp.add_argument("-o", "--output", help="output Ossie YAML file (default: stdout)")
    imp.add_argument("--name", help="Ossie model name (default: the model file's name)")
    imp.add_argument("-d", "--dialect",
                     help="dialect of the project's SQL (e.g. BIGQUERY, SNOWFLAKE); "
                          "default ANSI_SQL")
    return parser


def _read_project(path):
    """Collect every `.lkml` file under `path` as {relative path: text}."""
    if not os.path.isdir(path):
        raise ConversionError(f"'{path}' is not a directory")
    files = {}
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [d for d in sorted(dirnames) if not d.startswith(".")]
        for fname in sorted(filenames):
            if not fname.endswith(".lkml"):
                continue
            rel = os.path.relpath(os.path.join(dirpath, fname), path).replace(os.sep, "/")
            with open(os.path.join(dirpath, fname)) as fh:
                files[rel] = fh.read()
    if not files:
        raise ConversionError(f"no .lkml files under '{path}'")
    return files


def _print_warning(message, category, filename, lineno, file=None, line=None):
    print(f"Warning: {message}", file=sys.stderr)


def main(argv=None):
    args = _build_parser().parse_args(argv)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("always")
            warnings.showwarning = _print_warning
            out = convert_looker_to_ossie(_read_project(args.input),
                                          model_name=args.name, dialect=args.dialect)
        if args.output:
            with open(args.output, "w") as fh:
                fh.write(out)
        else:
            sys.stdout.write(out)
    except (ConversionError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
