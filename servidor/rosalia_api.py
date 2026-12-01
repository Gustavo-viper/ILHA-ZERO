#!/usr/bin/env python3
"""API mínima da lista de presença da festa da Dona Rosália.

Só usa a biblioteca padrão do Python. Guarda os convidados num arquivo JSON.

Rotas (todas sob /api/):
  POST   /api/confirmar           público: {"nome": "..."} confirma presença pelo convite
  GET    /api/convidados          organização (cabeçalho X-Chave): lista
  POST   /api/convidados          organização: {"nome": "..."} adiciona
  PATCH  /api/convidados/<id>     organização: {"presente": true|false}
  DELETE /api/convidados/<id>     organização: remove
  GET    /api/notas               organização: {"texto": "...", "quando": "..."}
  PUT    /api/notas               organização: {"texto": "..."} bloco de notas "quem leva o quê"
"""
import hmac
import json
import os
import re
import secrets
import threading
import time
import unicodedata
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORTA = int(os.environ.get("ROSALIA_PORTA", "8787"))
PASTA = os.environ.get("STATE_DIRECTORY") or os.environ.get("ROSALIA_DADOS", "./dados")
ARQ_DADOS = os.path.join(PASTA, "convidados.json")
ARQ_CHAVE = os.path.join(PASTA, "chave")
ARQ_NOTAS = os.path.join(PASTA, "notas.json")
MAX_CORPO = 2048
MAX_CORPO_NOTAS = 64 * 1024
MAX_NOTAS = 20000
MAX_NOME = 60
MAX_CONVIDADOS = 1000
LIMITE_POR_MINUTO = 20

trava = threading.Lock()
acessos = {}


def agora():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ler_chave():
    os.makedirs(PASTA, exist_ok=True)
    if not os.path.exists(ARQ_CHAVE):
        chave = secrets.token_urlsafe(9)
        with open(ARQ_CHAVE, "w") as f:
            f.write(chave)
        os.chmod(ARQ_CHAVE, 0o600)
    with open(ARQ_CHAVE) as f:
        return f.read().strip()


def carregar():
    try:
        with open(ARQ_DADOS) as f:
            dados = json.load(f)
        return dados if isinstance(dados, list) else []
    except (FileNotFoundError, ValueError):
        return []


def salvar(lista, arquivo=ARQ_DADOS):
    tmp = arquivo + ".tmp"
    with open(tmp, "w") as f:
        json.dump(lista, f, ensure_ascii=False, indent=1)
    os.replace(tmp, arquivo)


def carregar_notas():
    try:
        with open(ARQ_NOTAS) as f:
            dados = json.load(f)
        return dados if isinstance(dados, dict) else {"texto": "", "quando": None}
    except (FileNotFoundError, ValueError):
        return {"texto": "", "quando": None}


def limpar_nome(nome):
    if not isinstance(nome, str):
        return ""
    nome = "".join(c for c in nome if unicodedata.category(c)[0] != "C")
    return re.sub(r"\s+", " ", nome).strip()[:MAX_NOME]


def chave_nome(nome):
    sem_acento = unicodedata.normalize("NFKD", nome.casefold())
    return "".join(c for c in sem_acento if not unicodedata.combining(c))


CHAVE = ler_chave()


class Api(BaseHTTPRequestHandler):
    server_version = "RosaliaAPI"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass  # não registra nomes de convidados nos logs

    def responder(self, status, corpo=None):
        dados = json.dumps(corpo if corpo is not None else {}, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def ip(self):
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def limitado(self):
        minuto = int(time.time() // 60)
        k = (self.ip(), minuto)
        with trava:
            for chave in [c for c in acessos if c[1] != minuto]:
                del acessos[chave]
            acessos[k] = acessos.get(k, 0) + 1
            return acessos[k] > LIMITE_POR_MINUTO

    def corpo(self, limite=MAX_CORPO):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if n <= 0 or n > limite:
            return None
        try:
            dados = json.loads(self.rfile.read(n))
            return dados if isinstance(dados, dict) else None
        except ValueError:
            return None

    def autorizado(self):
        return hmac.compare_digest(self.headers.get("X-Chave", "").encode(), CHAVE.encode())

    def rota(self):
        partes = self.path.split("?")[0].strip("/").split("/")
        return partes

    def adicionar(self, nome, presente, origem):
        lista = carregar()
        k = chave_nome(nome)
        for c in lista:
            if chave_nome(c["nome"]) == k:
                if presente and not c.get("presente"):
                    c["presente"] = True
                    c["origem"] = origem
                    c["quando"] = agora()
                    salvar(lista)
                return c, False
        if len(lista) >= MAX_CONVIDADOS:
            return None, False
        novo = {"id": secrets.token_hex(6), "nome": nome, "presente": presente,
                "origem": origem, "quando": agora() if presente else None}
        lista.append(novo)
        salvar(lista)
        return novo, True

    # ---------- métodos ----------
    def do_GET(self):
        if self.rota() == ["api", "notas"]:
            if not self.autorizado():
                return self.responder(401, {"erro": "senha incorreta"})
            with trava:
                return self.responder(200, carregar_notas())
        if self.rota() != ["api", "convidados"]:
            return self.responder(404, {"erro": "não encontrado"})
        if not self.autorizado():
            return self.responder(401, {"erro": "senha incorreta"})
        with trava:
            self.responder(200, carregar())

    def do_POST(self):
        r = self.rota()
        if r == ["api", "confirmar"]:
            if self.limitado():
                return self.responder(429, {"erro": "muitas tentativas, espere um minuto"})
            dados = self.corpo()
            nome = limpar_nome(dados.get("nome")) if dados else ""
            if len(nome) < 2:
                return self.responder(400, {"erro": "escreva seu nome"})
            with trava:
                c, _ = self.adicionar(nome, True, "convite")
            if not c:
                return self.responder(507, {"erro": "lista cheia"})
            return self.responder(200, {"ok": True, "nome": c["nome"]})
        if r == ["api", "convidados"]:
            if not self.autorizado():
                return self.responder(401, {"erro": "senha incorreta"})
            dados = self.corpo()
            nome = limpar_nome(dados.get("nome")) if dados else ""
            if not nome:
                return self.responder(400, {"erro": "nome vazio"})
            with trava:
                c, novo = self.adicionar(nome, bool(dados.get("presente")), "manual")
            if not c:
                return self.responder(507, {"erro": "lista cheia"})
            return self.responder(201 if novo else 200, c)
        self.responder(404, {"erro": "não encontrado"})

    def alterar(self, apagar):
        r = self.rota()
        if len(r) != 3 or r[:2] != ["api", "convidados"]:
            return self.responder(404, {"erro": "não encontrado"})
        if not self.autorizado():
            return self.responder(401, {"erro": "senha incorreta"})
        dados = None if apagar else self.corpo()
        if not apagar and (dados is None or "presente" not in dados):
            return self.responder(400, {"erro": "dados inválidos"})
        with trava:
            lista = carregar()
            alvo = next((c for c in lista if c["id"] == r[2]), None)
            if not alvo:
                return self.responder(404, {"erro": "convidado não encontrado"})
            if apagar:
                lista.remove(alvo)
            else:
                alvo["presente"] = bool(dados["presente"])
                alvo["quando"] = agora() if alvo["presente"] else None
                if alvo["presente"]:
                    alvo["origem"] = "manual"
            salvar(lista)
        self.responder(200, {"ok": True})

    def do_PUT(self):
        if self.rota() != ["api", "notas"]:
            return self.responder(404, {"erro": "não encontrado"})
        if not self.autorizado():
            return self.responder(401, {"erro": "senha incorreta"})
        dados = self.corpo(MAX_CORPO_NOTAS)
        if dados is None or not isinstance(dados.get("texto"), str):
            return self.responder(400, {"erro": "dados inválidos"})
        notas = {"texto": dados["texto"].replace("\x00", "")[:MAX_NOTAS], "quando": agora()}
        with trava:
            salvar(notas, ARQ_NOTAS)
        self.responder(200, {"ok": True, "quando": notas["quando"]})

    def do_PATCH(self):
        self.alterar(False)

    def do_DELETE(self):
        self.alterar(True)


if __name__ == "__main__":
    os.makedirs(PASTA, exist_ok=True)
    servidor = ThreadingHTTPServer(("127.0.0.1", PORTA), Api)
    print(f"API da festa ouvindo em 127.0.0.1:{PORTA}", flush=True)
    servidor.serve_forever()
