"""Run the FEX invoice test batch against the local comparator."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


def call(url, *, data=None, content_type=None, trace=None):
    headers = {}
    if content_type:
        headers["Content-Type"] = content_type
    if trace:
        headers["X-FEX-Flow-ID"] = trace
    request = Request(url, data=data, headers=headers)
    try:
        response = urlopen(request, timeout=620)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, json.load(response)


def upload(base, path, trace):
    boundary = "invoice-" + uuid4().hex
    header = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"'
        "\r\nContent-Type: application/pdf\r\n\r\n"
    ).encode("ascii")
    body = header + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode("ascii")
    return call(base + "/api/document", data=body, content_type=f"multipart/form-data; boundary={boundary}", trace=trace)


def differences(fields, output):
    values = {**output, "item_count": len(output.get("line_items", []))}
    return {
        field: {"expected": expected, "actual": values.get(field)}
        for field, expected in fields.items()
        if field not in values or values[field] != expected
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8792)
    parser.add_argument("--live", action="store_true", help="Use the Anthropic account configured in the local app.")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    home = Path(__file__).resolve().parent
    cases = json.loads((home / "casos.json").read_text(encoding="utf-8"))
    _, setup = call(base + "/api/status")
    if args.live and not setup["liveReady"]:
        parser.exit(2, "Claude no está configurado en el comparador local.\n")

    results = []
    for case in cases:
        trace = str(uuid4())
        upload_code, read = upload(base, home / case["file"], trace)
        result = {
            "id": case["id"], "group": case["group"], "flowId": trace,
            "uploadStatus": upload_code, "ocrMethod": read.get("method"),
        }
        success = upload_code == case["expectedUploadStatus"]
        if upload_code != 200:
            result["uploadError"] = read.get("error")
        elif case["handling"] == "review_issuer":
            success = success and bool(read.get("issuerMissing"))
            result["issuerReview"] = bool(read.get("issuerMissing"))
            payload = {"documentText": read["documentText"], "providerCuit": ""}
            compare_code, _ = call(
                base + "/api/compare", data=json.dumps(payload).encode(), content_type="application/json", trace=trace,
            )
            result["compareStatus"] = compare_code
            success = success and compare_code == 400
        elif case["handling"] == "compare":
            payload = {"documentText": read["documentText"], "providerCuit": case["providerCuit"]}
            if not args.live:
                payload["baselineJson"] = json.dumps(case["simulatedBaseline"], ensure_ascii=False)
            compare_code, comparison = call(
                base + "/api/compare", data=json.dumps(payload).encode(), content_type="application/json", trace=trace,
            )
            warnings = comparison.get("diagnostics", [])
            missing = sorted(set(case["expectedDiagnostics"]) - set(warnings))
            required = comparison.get("reviewRequired", [])
            missing_required = sorted(set(case.get("expectedReviewRequired", [])) - set(required))
            result.update(
                compareStatus=compare_code, diagnostics=warnings, missingExpectedDiagnostics=missing,
                changedFields=comparison.get("changedFields", []), reviewRequired=required,
                missingExpectedReview=missing_required,
            )
            if compare_code == 200:
                result["baselineDifferences"] = differences(case["referenceFields"], comparison["baseline"])
                result["withRulesDifferences"] = differences(case["referenceFields"], comparison["corrected"])
            else:
                result["compareError"] = comparison.get("error")
            success = success and compare_code == 200 and not missing and not missing_required
            if case["group"] == "happy":
                success = success and not required
            if args.live or case["group"] == "happy":
                success = success and not result.get("withRulesDifferences")
        result["flowChecksPassed"] = success
        results.append(result)
        print(f"{result['id']} {result['uploadStatus']} {result.get('compareStatus', '-')} {'OK' if success else 'REVISAR'}")

    report = {
        "mode": "Claude configurado" if args.live else "JSON basal simulado",
        "model": setup["model"] if args.live else None,
        "cases": len(results),
        "checksPassed": sum(result["flowChecksPassed"] for result in results),
        "results": results,
    }
    path = args.out or home / ("resultados-claude.json" if args.live else "resultados-locales.json")
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{report['checksPassed']}/{report['cases']} casos cumplieron las comprobaciones previstas.")
    return 0 if report["checksPassed"] == report["cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
