"""Start one explicitly approved manual P02 pilot on the local workstation."""

import argparse
from contextlib import ExitStack
from datetime import date
from getpass import getpass
from hashlib import sha256
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import secrets
import subprocess

from p02_live_evaluation import MAXIMUM, live_server, state_environment
from p02_stage20 import ROOT, PYTHON, process


def profile_from_disk():
    private = Path(os.environ["LOCALAPPDATA"])/"EXIR/P02/V1"
    private = private.resolve(strict=True)
    acl_check = """
$ErrorActionPreference='Stop'
$acl=Get-Acl -LiteralPath $env:P02_PILOT_PRIVATE
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
$rules=$acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
if (!$acl.AreAccessRulesProtected -or @($rules | Where-Object IdentityReference -ne $sid).Count) {exit 2}
"""
    subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",acl_check],
                   env={**os.environ,"P02_PILOT_PRIVATE":str(private)}, check=True, capture_output=True)
    profile_file = private/"approval.json"
    if profile_file.resolve().parent != private or profile_file.stat().st_size > 8192:
        raise ValueError("private approval file required")
    values = json.loads(profile_file.read_text(encoding="utf-8-sig"))
    kind, scope = values["kind"], values["scope"]
    start,end = map(date.fromisoformat, values["dates"])
    fields = set(values["fields"])
    expected_prefix = "r" if kind == "supply" else "k"
    allowed_fields = {"documents","approval_actor" if kind == "approval" else "quantities"}
    if (values.get("approved") is not True or kind not in {"order","approval","supply"}
        or not re.fullmatch(expected_prefix+r":[1-9][0-9]{0,14}", scope)
        or (kind != "supply" and int(scope[2:]) > 2_147_483_647)
        or not 0 <= (end-start).days <= 6 or not 2 <= values["attempts"] <= 10
        or type(values["attempts"]) is not int or values["operator"] != "p02-hybrid"
        or "documents" not in fields or not fields <= allowed_fields
        or str(IPv4Address(values["address"])) != values["address"]
        or type(values["interface"]) is not int or not values["interface"] > 0):
        raise ValueError("approval does not match the controlled pilot profile")
    values["metadata_only"] = []
    return private, values


def setup_identities(state, env, profile):
    password = getpass("Choose the specialist's local P02 password: ")
    if not 8 <= len(password) <= 128:
        raise ValueError("specialist password must be 8–128 characters")
    bootstrap = ("import json,sys; from app import p02_evaluation as p; "
                 "pw=iter(json.load(sys.stdin)); p.getpass=lambda _:next(pw); p.initialize_identities()")
    subprocess.run([str(PYTHON),"-B","-c",bootstrap],cwd=ROOT/"backend",env=env,
                   input=json.dumps([password,secrets.token_urlsafe(27)]),text=True,check=True)
    grant_path=state/"grants.json"
    grants=json.loads(grant_path.read_text(encoding="utf-8"))
    primary=next(grant for grant in grants["users"].values() if grant["role"]=="hybrid")
    primary.update(scopes={profile["scope"]:["read","refresh"]},
                   fields=[field for field in profile["fields"] if field!="documents"])
    grant_path.write_text(json.dumps(grants),encoding="utf-8")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--initialize",action="store_true",help="Set up the approved specialist once, without starting services")
    parser.add_argument("--disabled",action="store_true",help="Start local auth and legacy shell with P02 and its source disabled")
    args=parser.parse_args()
    try:
        private,profile=profile_from_disk()
    except Exception:
        raise SystemExit("Protected and approved V1 profile required. See the run guide.") from None
    state=private/"state"
    state.mkdir(exist_ok=True)
    if state.resolve().parent!=private:
        raise SystemExit("State must remain under the approved directory")
    binding=sha256(json.dumps(profile,sort_keys=True).encode()).hexdigest()
    binding_path=state/"approved-profile.sha256"
    env=state_environment(state,(8018,8008,5188),profile["kind"],profile,profile["dates"],MAXIMUM)
    env.pop("P02_ISOLATED_PROXY")
    env.update(EXIR_STAGE20C_OFFLINE="1",FINANCE_API_URL=env["FINANCE_API"],SALES_API="http://127.0.0.1:8008",
               UNIFIED_HOST="127.0.0.1",SALES_AUTH_ENABLED="true",P02_MANUAL_PILOT_LIMIT=str(profile["attempts"]))
    if args.initialize:
        if binding_path.exists():
            raise SystemExit("Pilot already initialized. Preserve its state and consumed markers.")
        setup_identities(state,env,profile)
        with binding_path.open("x",encoding="ascii") as stream:
            stream.write(binding)
        print("Specialist initialized. Start the pilot without --initialize.")
        return
    if not binding_path.is_file() or binding_path.read_text(encoding="ascii")!=binding:
        raise SystemExit("Pilot state must match its original approved profile")
    if args.disabled:
        env.update(P02_UI_ENABLED="0",P02_SOURCE_ENABLED="0")
    with ExitStack() as stack:
        for service,directory,port,check in (
            ("finance",ROOT/"backend",8018,"/api/v1/auth/status"),
            ("sales",ROOT/"sales/backend",8008,"/__stage20c_ready"),
        ):
            command=live_server("p02_platform_offline_app:app",port)+["--app-dir",str(Path(__file__).parent)]
            stack.enter_context(process(command,directory,{**env,"EXIR_STAGE20C_SERVICE":service},
                                        f"http://127.0.0.1:{port}"+check))
        stack.enter_context(process(["node","server.mjs"],ROOT/"unified",env,"http://127.0.0.1:5188/"))
        print("http://127.0.0.1:5188/operations/hybrid",flush=True)
        try:
            input("Press Enter to stop the owned services. ")
        except (KeyboardInterrupt,EOFError):
            pass


if __name__=="__main__":
    main()
