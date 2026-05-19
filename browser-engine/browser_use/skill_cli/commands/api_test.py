"""CLI commands for API testing via Testoriumz."""

import argparse
import json
import sys

import httpx


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register api-test commands."""
    api_parser = subparsers.add_parser("api-test", help="API testing commands")
    api_sub = api_parser.add_subparsers(dest="api_action")

    # api-test run
    run_parser = api_sub.add_parser("run", help="Execute an API test")
    run_parser.add_argument("--url", required=True, help="API endpoint URL")
    run_parser.add_argument("--method", default="GET", choices=["GET", "POST", "PUT", "PATCH", "DELETE"])
    run_parser.add_argument("--body", default=None, help="Request body (JSON string)")
    run_parser.add_argument("--headers", default=None, help="Headers as JSON")
    run_parser.add_argument("--expected-status", type=int, default=None)
    run_parser.add_argument("--db-url", default=None, help="Target DB connection string")
    run_parser.add_argument("--check-table", action="append", default=[], help="Table to check (repeatable)")
    run_parser.add_argument("--expect-row", default=None, help="Expected row as JSON")

    # api-test generate
    gen_parser = api_sub.add_parser("generate", help="Generate API tests from natural language")
    gen_parser.add_argument("description", help="Natural language description")

    # api-test suite
    suite_parser = api_sub.add_parser("suite", help="Run a Testoriumz suite")
    suite_sub = suite_parser.add_subparsers(dest="suite_action")
    suite_run = suite_sub.add_parser("run", help="Execute a suite")
    suite_run.add_argument("--suite-id", type=int, required=True)
    suite_run.add_argument("--testoriumz-url", default="http://localhost:3000")


def handle(args: argparse.Namespace) -> None:
    """Handle api-test commands."""
    if not hasattr(args, "api_action") or not args.api_action:
        print("Usage: browser-use api-test {run|generate|suite}")
        sys.exit(1)

    if args.api_action == "run":
        _handle_run(args)
    elif args.api_action == "generate":
        _handle_generate(args)
    elif args.api_action == "suite":
        _handle_suite(args)


def _handle_run(args: argparse.Namespace) -> None:
    """Execute a single API test."""
    headers = json.loads(args.headers) if args.headers else {}
    body = args.body

    print(f"\n{'='*60}")
    print(f"  API Test: {args.method} {args.url}")
    print(f"{'='*60}\n")

    try:
        with httpx.Client(timeout=30.0) as client:
            response = client.request(
                method=args.method,
                url=args.url,
                content=body,
                headers={**headers, "Content-Type": "application/json"} if body else headers,
            )

        status_ok = (
            response.status_code == args.expected_status
            if args.expected_status
            else response.is_success
        )

        print(f"  Status:  {response.status_code} {'PASS' if status_ok else 'FAIL'}")
        print(f"  Time:    {response.elapsed.total_seconds() * 1000:.0f}ms")
        print(f"  Size:    {len(response.content)} bytes")

        try:
            body_json = response.json()
            body_str = json.dumps(body_json, indent=2)
            if len(body_str) > 2000:
                body_str = body_str[:2000] + "\n... [truncated]"
            print(f"\n  Response:\n{body_str}")
        except Exception:
            print(f"\n  Response: {response.text[:500]}")

        if args.db_url and args.check_table:
            print(f"\n  DB Verification:")
            _verify_db(args.db_url, args.check_table, args.expect_row)

        print(f"\n{'='*60}")
        sys.exit(0 if status_ok else 1)

    except httpx.RequestError as e:
        print(f"  ERROR: {e}")
        sys.exit(1)


def _verify_db(db_url: str, tables: list[str], expect_row: str | None) -> None:
    """Verify DB state after API call."""
    try:
        import psycopg2
        conn = psycopg2.connect(db_url, options="-c default_transaction_read_only=on")
        cur = conn.cursor()

        for table in tables:
            cur.execute(f'SELECT COUNT(*) FROM "{table}"')
            count = cur.fetchone()[0]
            print(f"    {table}: {count} rows")

            if expect_row:
                expected = json.loads(expect_row)
                conditions = " AND ".join(f'"{k}" = %s' for k in expected.keys())
                cur.execute(f'SELECT COUNT(*) FROM "{table}" WHERE {conditions}', list(expected.values()))
                match_count = cur.fetchone()[0]
                status = "FOUND" if match_count > 0 else "NOT FOUND"
                print(f"    Expected row: {status}")

        conn.close()
    except ImportError:
        print("    psycopg2 not installed - skipping DB verification")
    except Exception as e:
        print(f"    DB Error: {e}")


def _handle_generate(args: argparse.Namespace) -> None:
    print(f"Generating API tests for: {args.description}")
    print("(LLM generation not yet implemented - coming in Phase 2)")


def _handle_suite(args: argparse.Namespace) -> None:
    if not hasattr(args, "suite_action") or args.suite_action != "run":
        print("Usage: browser-use api-test suite run --suite-id <id>")
        sys.exit(1)
    print(f"Triggering suite {args.suite_id} on {args.testoriumz_url}")
    print("(Suite trigger not yet implemented - coming in Phase 2)")
