"""AWS infrastructure: Terraform, Serverless Framework, CloudFormation/SAM and CDK constructs."""

from __future__ import annotations

import re
from typing import Any, Dict, List

from ..knowledge import AWS_RESOURCE_LABELS, CFN_TYPE_LABELS
from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification, slugify
from ..scanner import ScanContext, line_at
from .base import Extractor, register
from .manifests import get_deps

TF_RESOURCE_RE = re.compile(r"^\s*resource\s+\"(aws_\w+)\"\s+\"([\w-]+)\"\s*\{", re.M)
TF_PROVIDER_RE = re.compile(r"^\s*provider\s+\"aws\"", re.M)
TF_REF_RE = re.compile(r"(?<![\"\w])(aws_\w+)\.([\w-]+)\b")
CDK_TS_RE = re.compile(r"new\s+(\w+)\.(\w+)\(\s*this\s*,\s*['\"]([\w-]+)['\"]")
CDK_PY_RE = re.compile(r"\b(\w+)\.(\w+)\(\s*self\s*,\s*['\"]([\w-]+)['\"]")
CODE_LINKS = {"S3 bucket": "AWS S3", "SQS queue": "AWS SQS", "SNS topic": "AWS SNS", "DynamoDB table": "AWS DynamoDB",
              "Lambda function": "AWS Lambda", "Cognito user pool": "AWS Cognito"}


def _block(text: str, start: int) -> str:
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return text[start:]


@register
class AwsExtractor(Extractor):
    name = "aws"
    priority = 65
    description = "AWS resources from Terraform, Serverless, CloudFormation/SAM and CDK"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        deps = get_deps(ctx)
        return bool(ctx.glob("*.tf", "serverless.yml", "serverless.yaml", "template.yaml", "template.yml",
                             "*.template.yaml", "*.template.json", "cdk.json")) or deps.has_js("aws-cdk-lib") \
            or deps.has_py("aws-cdk-lib")

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        resources: Dict[str, Component] = {}
        self._terraform(ctx, model, resources)
        self._serverless(ctx, model, resources)
        self._cloudformation(ctx, model, resources)
        self._cdk(ctx, model, resources)
        if resources:
            model.add_technology("AWS", "cloud", [c.evidence[0] for c in list(resources.values())[:3]])
        # link code-level AWS integrations to the provisioned resources (inferred by service type)
        for comp in resources.values():
            ext_name = CODE_LINKS.get(comp.attrs.get("label", ""))
            if not ext_name:
                continue
            ext_id = f"ext:{slugify(ext_name)}"
            if ext_id in model.components:
                model.add_relation(Relation(ext_id, comp.id, "provisioned_as", comp.attrs.get("label", ""),
                                            Verification.INFERRED, evidence=comp.evidence[:1]))
            if comp.attrs.get("label", "").startswith("RDS"):
                for db in model.of_kind(Kind.DATABASE):
                    model.add_relation(Relation(db.id, comp.id, "provisioned_as", "RDS", Verification.INFERRED,
                                                evidence=comp.evidence[:1]))

    def _add(self, model: ArchitectureModel, resources: Dict[str, Component], rid: str, name: str, rtype: str,
             label: str, ev: Evidence, source: str, attrs: Dict[str, Any] = None) -> Component:
        comp = model.add_component(
            Component(
                id=rid,
                name=f"{name} ({label})",
                kind=Kind.INFRA,
                layer=Layer.INFRA,
                evidence=[ev],
                attrs={"resource_type": rtype, "label": label, "source": source, "cloud": "AWS", **(attrs or {})},
                keywords=[name.lower(), "aws", "infra"] + label.lower().split(),
            )
        )
        resources[rid] = comp
        return comp

    def _terraform(self, ctx: ScanContext, model: ArchitectureModel, resources: Dict[str, Component]) -> None:
        tf_files = ctx.glob("*.tf")
        if not tf_files:
            return
        bodies: Dict[str, str] = {}
        for rel in tf_files:
            text = ctx.read(rel) or ""
            if TF_PROVIDER_RE.search(text):
                model.add_technology("Terraform", "infra", [Evidence(rel, line_at(text, TF_PROVIDER_RE.search(text).start()),
                                                                     "provider", "aws")])
            for m in TF_RESOURCE_RE.finditer(text):
                rtype, name = m.group(1), m.group(2)
                label = AWS_RESOURCE_LABELS.get(rtype, rtype.replace("aws_", "").replace("_", " "))
                rid = f"infra:tf:{rtype}.{name}"
                self._add(model, resources, rid, name, rtype, label, Evidence(rel, line_at(text, m.start()),
                                                                              f"{rtype}.{name}", "terraform resource"),
                          "terraform")
                bodies[rid] = (rel, line_at(text, m.start()), _block(text, m.end() - 1))  # type: ignore[assignment]
        if tf_files and not any(r.startswith("infra:tf:") for r in resources):
            model.add_unknown("infrastructure", "Terraform files found but no AWS resources detected")
        for rid, (rel, line, body) in bodies.items():  # type: ignore[misc]
            for ref in TF_REF_RE.finditer(body):
                target = f"infra:tf:{ref.group(1)}.{ref.group(2)}"
                if target in resources and target != rid:
                    model.add_relation(Relation(rid, target, "references", ref.group(1).replace("aws_", ""),
                                                Verification.VERIFIED,
                                                evidence=[Evidence(rel, line + body.count("\n", 0, ref.start()),
                                                                   f"{ref.group(1)}.{ref.group(2)}")]))

    def _serverless(self, ctx: ScanContext, model: ArchitectureModel, resources: Dict[str, Component]) -> None:
        for rel in ctx.glob("serverless.yml", "serverless.yaml"):
            data = ctx.yaml(rel)
            if not isinstance(data, dict):
                continue
            provider = data.get("provider")
            pname = provider.get("name") if isinstance(provider, dict) else provider
            if pname != "aws":
                continue
            text = ctx.read(rel) or ""
            model.add_technology("Serverless Framework", "infra", [Evidence(rel)])
            for fname, fdef in (data.get("functions") or {}).items():
                if not isinstance(fdef, dict):
                    continue
                line = text.count("\n", 0, max(text.find(f"{fname}:"), 0)) + 1
                events = []
                for ev in fdef.get("events") or []:
                    if isinstance(ev, dict):
                        for etype, edef in ev.items():
                            if etype in ("http", "httpApi") and isinstance(edef, dict):
                                events.append(f"{str(edef.get('method', 'ANY')).upper()} /{str(edef.get('path', '')).lstrip('/')}")
                            else:
                                events.append(etype)
                self._add(model, resources, f"infra:sls:{fname}", fname, "aws_lambda_function", "Lambda function",
                          Evidence(rel, line, fname, f"handler {fdef.get('handler')}"), "serverless",
                          {"handler": fdef.get("handler"), "events": events})

    def _cloudformation(self, ctx: ScanContext, model: ArchitectureModel, resources: Dict[str, Component]) -> None:
        for rel in ctx.glob("template.yaml", "template.yml", "*.template.yaml", "*.template.yml", "*.template.json"):
            data = ctx.json(rel) if rel.endswith(".json") else ctx.yaml(rel)
            if not isinstance(data, dict) or not isinstance(data.get("Resources"), dict):
                continue
            if "AWSTemplateFormatVersion" not in data and "Transform" not in data:
                continue
            text = ctx.read(rel) or ""
            model.add_technology("CloudFormation", "infra", [Evidence(rel)])
            for lid, res in data["Resources"].items():
                if not isinstance(res, dict):
                    continue
                rtype = str(res.get("Type", ""))
                label = CFN_TYPE_LABELS.get(rtype, rtype.split("::")[-1])
                line = text.count("\n", 0, max(text.find(f"{lid}:"), 0)) + 1
                self._add(model, resources, f"infra:cfn:{lid}", lid, rtype, label, Evidence(rel, line, lid, rtype),
                          "cloudformation")
            for lid, res in data["Resources"].items():
                for ref in _refs(res):
                    target = f"infra:cfn:{ref}"
                    if target in resources and ref != lid:
                        model.add_relation(Relation(f"infra:cfn:{lid}", target, "references", "Ref",
                                                    Verification.VERIFIED, evidence=resources[f"infra:cfn:{lid}"].evidence[:1]))

    def _cdk(self, ctx: ScanContext, model: ArchitectureModel, resources: Dict[str, Component]) -> None:
        deps = get_deps(ctx)
        if not (deps.has_js("aws-cdk-lib") or deps.has_py("aws-cdk-lib") or ctx.glob("cdk.json")):
            return
        model.add_technology("AWS CDK", "infra", deps.js_evidence("aws-cdk-lib")[:1] or deps.py_evidence("aws-cdk-lib")[:1])
        for rel in ctx.paths("typescript") + ctx.paths("python") + ctx.paths("javascript"):
            text = ctx.read(rel) or ""
            if "aws-cdk-lib" not in text and "aws_cdk" not in text:
                continue
            pattern = CDK_PY_RE if rel.endswith(".py") else CDK_TS_RE
            for m in pattern.finditer(text):
                ns, cls, cid = m.groups()
                label = f"{ns}.{cls}"
                self._add(model, resources, f"infra:cdk:{cid}", cid, label, label,
                          Evidence(rel, line_at(text, m.start()), cid, f"new {label}()"), "cdk")


def _refs(node: Any) -> List[str]:
    out: List[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("!Ref", "Ref") and isinstance(v, str):
                out.append(v)
            elif k in ("!GetAtt", "Fn::GetAtt"):
                out.append(v[0] if isinstance(v, list) else str(v).split(".")[0])
            else:
                out.extend(_refs(v))
    elif isinstance(node, list):
        for v in node:
            out.extend(_refs(v))
    return out
