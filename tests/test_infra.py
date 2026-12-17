"""Tests for SPEC.md criteria 15.1, 15.4 (offline parts) and 15.5."""
import ast
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).parent.parent
TEMPLATE = ROOT / "infra" / "rag.yaml"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"

AMI_PARAM_TYPE = "AWS::EC2::Image::Id"
BADGE_URL = "https://github.com/kota511/shu-study-assistant/actions/workflows/ci.yml/badge.svg"


class CfnLoader(yaml.SafeLoader):
    pass


def _tag(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> dict[str, Any]:
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    name = "Ref" if suffix == "Ref" else f"Fn::{suffix}"
    if name == "Fn::GetAtt" and isinstance(value, str):
        value = value.split(".", 1)
    return {name: value}


CfnLoader.add_multi_constructor("!", _tag)


def template() -> dict[str, Any]:
    assert TEMPLATE.exists(), "infra/rag.yaml does not exist"
    data = yaml.load(TEMPLATE.read_text(encoding="utf-8"), Loader=CfnLoader)
    assert isinstance(data, dict)
    return data


def resources_of(type_name: str) -> list[dict[str, Any]]:
    return [r for r in template().get("Resources", {}).values() if r.get("Type") == type_name]


def names_of(type_name: str) -> list[str]:
    return [n for n, r in template().get("Resources", {}).items() if r.get("Type") == type_name]


def props(type_name: str) -> dict[str, Any]:
    found = resources_of(type_name)
    assert len(found) == 1, f"expected exactly one {type_name}, found {len(found)}"
    return found[0].get("Properties", {})


def is_ref(value: Any, name: str) -> bool:
    return value == {"Ref": name}


def text_of(value: Any) -> str:
    """Flatten a value (including intrinsic function dicts) to one string."""
    if isinstance(value, dict):
        return " ".join(text_of(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(text_of(v) for v in value)
    return str(value)


def ingress_rules() -> list[dict[str, Any]]:
    rules = list(props("AWS::EC2::SecurityGroup").get("SecurityGroupIngress", []))
    rules += [r.get("Properties", {}) for r in resources_of("AWS::EC2::SecurityGroupIngress")]
    return rules


def rules_for_port(port: int) -> list[dict[str, Any]]:
    return [
        r
        for r in ingress_rules()
        if int(r.get("FromPort", -1)) == port and int(r.get("ToPort", -2)) == port
    ]


# ---------- 15.1 security group ----------

def test_ssh_rule_exists_for_port_22_tcp() -> None:
    rules = rules_for_port(22)
    assert len(rules) == 1
    assert str(rules[0].get("IpProtocol")) == "tcp"


def test_ssh_allowed_only_from_ssh_cidr_parameter() -> None:
    assert is_ref(rules_for_port(22)[0].get("CidrIp"), "SshCidr")


def test_ssh_cidr_parameter_is_declared() -> None:
    assert "SshCidr" in template().get("Parameters", {})


@pytest.mark.parametrize("port", [80, 443])
def test_web_ports_open_to_anywhere(port: int) -> None:
    rules = rules_for_port(port)
    assert len(rules) == 1
    assert str(rules[0].get("IpProtocol")) == "tcp"
    assert rules[0].get("CidrIp") == "0.0.0.0/0"


def test_no_other_inbound_rule() -> None:
    ports = sorted(int(r.get("FromPort", -1)) for r in ingress_rules())
    assert ports == [22, 80, 443]


def test_no_ipv6_or_group_source_rules() -> None:
    rules = ingress_rules()
    assert rules
    for rule in rules:
        assert "CidrIpv6" not in rule
        assert "SourceSecurityGroupId" not in rule


# ---------- 15.1 instance ----------

def test_exactly_one_instance() -> None:
    assert len(resources_of("AWS::EC2::Instance")) == 1


def test_instance_type_parameter_default_t3_small() -> None:
    assert template()["Parameters"]["InstanceType"]["Default"] == "t3.small"


def test_instance_type_parameter_allows_only_t3_small_and_micro() -> None:
    allowed = template()["Parameters"]["InstanceType"]["AllowedValues"]
    assert sorted(allowed) == ["t3.micro", "t3.small"]


def test_instance_uses_instance_type_parameter() -> None:
    assert is_ref(props("AWS::EC2::Instance").get("InstanceType"), "InstanceType")


def image_params() -> dict[str, Any]:
    params = template().get("Parameters", {})
    return {n: p for n, p in params.items() if p.get("Type") == AMI_PARAM_TYPE}


def test_image_parameter_is_plain_image_id_type() -> None:
    assert list(image_params()) == ["ImageId"]


def test_image_parameter_has_no_default() -> None:
    params = image_params()
    assert params
    assert "Default" not in params["ImageId"]


def test_no_ssm_image_parameter_is_left() -> None:
    types = [p.get("Type", "") for p in template().get("Parameters", {}).values()]
    assert not any(t.startswith("AWS::SSM::Parameter") for t in types)


def test_instance_image_comes_from_the_image_parameter() -> None:
    assert is_ref(props("AWS::EC2::Instance").get("ImageId"), "ImageId")


def test_imdsv2_required() -> None:
    assert props("AWS::EC2::Instance").get("MetadataOptions", {}).get("HttpTokens") == "required"


def test_imds_hop_limit_is_1() -> None:
    options = props("AWS::EC2::Instance").get("MetadataOptions", {})
    assert options.get("HttpPutResponseHopLimit") == 1


def root_disks() -> list[dict[str, Any]]:
    return props("AWS::EC2::Instance").get("BlockDeviceMappings", [])


def test_exactly_one_disk() -> None:
    assert len(root_disks()) == 1


def test_disk_is_20_gib() -> None:
    assert int(root_disks()[0]["Ebs"]["VolumeSize"]) == 20


def test_disk_is_gp3() -> None:
    assert root_disks()[0]["Ebs"]["VolumeType"] == "gp3"


def test_disk_is_encrypted() -> None:
    assert root_disks()[0]["Ebs"]["Encrypted"] in (True, "true")


def test_disk_is_the_root_device() -> None:
    assert root_disks()[0]["DeviceName"] == "/dev/sda1"


def test_cpu_credits_standard() -> None:
    credits = props("AWS::EC2::Instance").get("CreditSpecification", {})
    assert credits.get("CPUCredits") == "standard"


def test_key_pair_from_key_name_parameter() -> None:
    assert "KeyName" in template().get("Parameters", {})
    assert is_ref(props("AWS::EC2::Instance").get("KeyName"), "KeyName")


def test_instance_uses_the_security_group() -> None:
    sg_names = names_of("AWS::EC2::SecurityGroup")
    assert len(sg_names) == 1
    ids = props("AWS::EC2::Instance").get("SecurityGroupIds", [])
    assert sg_names[0] in text_of(ids)


def test_user_data_installs_docker() -> None:
    data = props("AWS::EC2::Instance").get("UserData")
    assert data is not None
    assert "docker" in text_of(data).lower()


def test_user_data_installs_compose_plugin() -> None:
    data = props("AWS::EC2::Instance").get("UserData")
    assert "compose" in text_of(data).lower()


# ---------- 15.1 elastic IP ----------

def test_one_elastic_ip() -> None:
    assert len(resources_of("AWS::EC2::EIP")) == 1


def test_elastic_ip_is_attached_to_the_instance() -> None:
    inst_names = names_of("AWS::EC2::Instance")
    assert len(inst_names) == 1
    eips = resources_of("AWS::EC2::EIP")
    assocs = [r.get("Properties", {}) for r in resources_of("AWS::EC2::EIPAssociation")]
    attached = any(is_ref(e.get("Properties", {}).get("InstanceId"), inst_names[0]) for e in eips)
    attached = attached or any(is_ref(a.get("InstanceId"), inst_names[0]) for a in assocs)
    assert attached


def test_template_has_no_other_resources() -> None:
    allowed = {
        "AWS::EC2::SecurityGroup",
        "AWS::EC2::SecurityGroupIngress",
        "AWS::EC2::Instance",
        "AWS::EC2::EIP",
        "AWS::EC2::EIPAssociation",
    }
    found = {r.get("Type") for r in template().get("Resources", {}).values()}
    assert found <= allowed, f"unexpected resource types: {sorted(found - allowed)}"
    assert len(resources_of("AWS::EC2::SecurityGroup")) == 1


# ---------- 15.1 outputs ----------

def test_output_instance_id() -> None:
    inst = names_of("AWS::EC2::Instance")
    assert inst
    outputs = template().get("Outputs", {})
    assert any(is_ref(o.get("Value"), inst[0]) for o in outputs.values())


def test_output_public_ip_is_the_elastic_ip() -> None:
    eip = names_of("AWS::EC2::EIP")
    assert eip
    outputs = template().get("Outputs", {})
    assert any(
        is_ref(o.get("Value"), eip[0]) or o.get("Value") == {"Fn::GetAtt": [eip[0], "PublicIp"]}
        for o in outputs.values()
    )


# ---------- 15.4 workflow ----------

def workflow() -> dict[Any, Any]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def workflow_triggers() -> Any:
    wf = workflow()
    return wf.get("on", wf.get(True))  # PyYAML reads a bare `on` key as True


def run_lines() -> list[str]:
    lines: list[str] = []
    for job in workflow()["jobs"].values():
        for step in job.get("steps", []):
            if "run" in step:
                lines.extend(str(step["run"]).splitlines())
    return lines


def test_workflow_runs_on_push() -> None:
    # Guards behaviour that must not change.
    assert "push" in workflow_triggers()


def test_workflow_runs_on_pull_request() -> None:
    # Guards behaviour that must not change.
    assert "pull_request" in workflow_triggers()


def test_workflow_push_has_no_branch_filter() -> None:
    # Guards behaviour that must not change: "every push".
    push = workflow_triggers()["push"] or {}
    for key in ("branches", "branches-ignore", "paths", "paths-ignore", "tags"):
        assert key not in push


def test_workflow_runs_pytest() -> None:
    assert any(re.search(r"\bpytest\b", line) for line in run_lines())


def test_workflow_pytest_has_no_skip_filter() -> None:
    lines = [line for line in run_lines() if re.search(r"\bpytest\b", line)]
    assert lines
    for line in lines:
        assert not re.search(r"(^|\s)(-k|-m|--deselect|--ignore|--ignore-glob)(\s|=|$)", line)
        arguments = re.split(r"\bpytest\b", line, maxsplit=1)[1].split()
        assert not any("/" in a or a.endswith(".py") or "::" in a for a in arguments)


def test_workflow_uses_no_secrets() -> None:
    # Guards behaviour that must not change.
    assert "secrets." not in WORKFLOW.read_text(encoding="utf-8")


def needed_groups() -> set[str]:
    """Groups whose packages the test files import (read from tests and pyproject)."""
    groups = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["dependency-groups"]
    imported: set[str] = set()
    for path in (ROOT / "tests").glob("*.py"):
        if path.name == "test_infra.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
    needed = {"dev"}  # pytest itself lives in dev
    for name, packages in groups.items():
        for spec in packages:
            package = re.split(r"[<>=!~\[ ]", spec, maxsplit=1)[0].lower().replace("-", "_")
            if package in imported:
                needed.add(name)
    return needed


def synced_groups() -> set[str] | None:
    """Groups named by `uv sync` lines; None means --all-groups."""
    groups: set[str] = set()
    for line in run_lines():
        if "uv sync" in line:
            if "--all-groups" in line:
                return None
            groups.update(re.findall(r"--group[ =](\S+)", line))
    return groups


def test_workflow_runs_uv_sync() -> None:
    # Guards behaviour that must not change.
    assert any("uv sync" in line for line in run_lines())


def test_workflow_installs_every_group_the_tests_need() -> None:
    synced = synced_groups()
    if synced is not None:
        assert needed_groups() <= synced


def test_workflow_installs_dev_group() -> None:
    # Guards behaviour that must not change.
    synced = synced_groups()
    assert synced is None or "dev" in synced


# ---------- 15.5 README badge ----------

def test_readme_shows_ci_badge_url() -> None:
    assert BADGE_URL in (ROOT / "README.md").read_text(encoding="utf-8")


def test_readme_badge_is_an_image() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert re.search(r"!\[[^\]]*\]\(" + re.escape(BADGE_URL) + r"[^)]*\)", text)
