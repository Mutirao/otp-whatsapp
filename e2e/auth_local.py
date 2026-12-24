"""Recria o container do Auth do Supabase local (t2b-supa) com outras variáveis.

O Auth lê a configuração só ao subir. Para trocar, por exemplo, a chave do
CAPTCHA no meio do teste, apagamos e subimos de novo o mesmo container, com o
mesmo nome, rede, rótulos e imagem. Só mexe em `supabase_auth_t2b-supa`.
"""

from __future__ import annotations

import json
import os
import subprocess
import time

import httpx

NOME = "supabase_auth_t2b-supa"


def _inspect() -> dict:
    out = subprocess.run(["docker", "inspect", NOME], capture_output=True, text=True, check=True).stdout
    return json.loads(out)[0]


def env_atual() -> dict[str, str]:
    return dict(e.split("=", 1) for e in _inspect()["Config"]["Env"])


def recria(muda: dict[str, str | None], api_url: str, anon: str) -> None:
    """Recria o Auth com `muda` aplicado às variáveis (None apaga a variável)."""
    info = _inspect()
    env = dict(e.split("=", 1) for e in info["Config"]["Env"])
    if all(env.get(k) == v for k, v in muda.items()):
        return
    for k, v in muda.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    cfg = info["Config"]
    rede, dados_rede = next(iter(info["NetworkSettings"]["Networks"].items()))
    args = ["docker", "run", "-d", "--name", NOME, "--network", rede,
            "--restart", info["HostConfig"]["RestartPolicy"]["Name"] or "no"]
    for a in dados_rede.get("Aliases") or []:
        args += ["--network-alias", a]
    for h in info["HostConfig"].get("ExtraHosts") or []:
        args += ["--add-host", h]
    for k, v in (cfg.get("Labels") or {}).items():
        args += ["--label", f"{k}={v}"]
    hc = cfg.get("Healthcheck") or {}
    if hc.get("Test") and hc["Test"][0] == "CMD-SHELL":
        args += ["--health-cmd", hc["Test"][1], "--health-interval", "10s", "--health-timeout", "2s",
                 "--health-retries", "3"]
    # As variáveis vão pelo ambiente do processo `docker run`, não pela linha de
    # comando (assim as chaves não aparecem no `ps`). O PATH do container vai escrito.
    proc_env = {**os.environ}
    for k, v in env.items():
        if k == "PATH":
            args += ["-e", f"PATH={v}"]
        else:
            args += ["-e", k]
            proc_env[k] = v
    args += [cfg["Image"], *(cfg.get("Cmd") or [])]
    subprocess.run(["docker", "rm", "-f", NOME], capture_output=True, check=True)
    subprocess.run(args, capture_output=True, check=True, env=proc_env)
    espera(api_url, anon)


def espera(api_url: str, anon: str, segundos: int = 60) -> None:
    fim = time.time() + segundos
    while time.time() < fim:
        try:
            r = httpx.get(api_url + "/auth/v1/settings", headers={"apikey": anon}, timeout=3)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError("o Auth não voltou depois de recriado")
