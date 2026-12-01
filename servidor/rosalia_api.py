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
  PUT    /api/notas               organização: {"texto": "..."} anotações da organização
  GET    /api/leva                público: lista "quem leva o quê" [{id, nome, leva}]
  POST   /api/leva                público: {"nome", "leva", "token"?} cria/atualiza a própria linha
                                  (com X-Chave a organização edita qualquer linha)
  DELETE /api/leva/<id>           organização: remove uma linha
"""
import hashlib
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
ARQ_LEVA = os.path.join(PASTA, "leva.json")
MAX_CORPO = 2048
MAX_CORPO_NOTAS = 64 * 1024
MAX_NOTAS = 20000
MAX_LEVA = 200
MAX_LINHAS_LEVA = 500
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


def carregar(arquivo=ARQ_DADOS):
    try:
        with open(arquivo) as f:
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


def limpar_texto(txt, limite):
    if not isinstance(txt, str):
        return ""
    txt = "".join(c for c in txt if unicodedata.category(c)[0] != "C")
    return re.sub(r"\s+", " ", txt).strip()[:limite]


def hash_token(token):
    return hashlib.sha256(str(token).encode()).hexdigest()


def leva_publico(lista):
    return sorted(({"id": x["id"], "nome": x["nome"], "leva": x["leva"]} for x in lista),
                  key=lambda x: chave_nome(x["nome"]))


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
        if self.rota() == ["api", "leva"]:
            with trava:
                return self.responder(200, leva_publico(carregar(ARQ_LEVA)))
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

    def salvar_leva(self):
        org = self.autorizado()
        if not org and self.limitado():
            return self.responder(429, {"erro": "muitas tentativas, espere um minuto"})
        dados = self.corpo()
        if dados is None:
            return self.responder(400, {"erro": "dados inválidos"})
        nome = limpar_nome(dados.get("nome"))
        leva = limpar_texto(dados.get("leva"), MAX_LEVA)
        if len(nome) < 2:
            return self.responder(400, {"erro": "escreva seu nome"})
        token = dados.get("token") if isinstance(dados.get("token"), str) else ""
        with trava:
            lista = carregar(ARQ_LEVA)
            alvo = None
            if org and dados.get("id"):
                alvo = next((x for x in lista if x["id"] == dados["id"]), None)
            if alvo is None:
                alvo = next((x for x in lista if chave_nome(x["nome"]) == chave_nome(nome)), None)
            novo_token = None
            if alvo is not None:
                dono = alvo.get("token")
                if not org and dono and not (token and hmac.compare_digest(dono, hash_token(token))):
                    return self.responder(409, {"erro": "esse nome já está na lista. Se for você, peça para a organização alterar"})
                if not org and not dono:
                    novo_token = secrets.token_urlsafe(16)
                    alvo["token"] = hash_token(novo_token)
                if not leva:
                    lista.remove(alvo)
                    salvar(lista, ARQ_LEVA)
                    return self.responder(200, {"ok": True, "removido": True})
                alvo["leva"] = leva
                if org:
                    alvo["nome"] = nome
                alvo["quando"] = agora()
            else:
                if not leva:
                    return self.responder(400, {"erro": "escreva o que vai levar"})
                if len(lista) >= MAX_LINHAS_LEVA:
                    return self.responder(507, {"erro": "lista cheia"})
                alvo = {"id": secrets.token_hex(6), "nome": nome, "leva": leva, "token": None, "quando": agora()}
                if not org:
                    novo_token = secrets.token_urlsafe(16)
                    alvo["token"] = hash_token(novo_token)
                lista.append(alvo)
            salvar(lista, ARQ_LEVA)
        resp = {"ok": True, "id": alvo["id"], "nome": alvo["nome"], "leva": alvo["leva"]}
        if novo_token:
            resp["token"] = novo_token
        return self.responder(200, resp)

    def do_POST(self):
        r = self.rota()
        if r == ["api", "leva"]:
            return self.salvar_leva()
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
        r = self.rota()
        if len(r) == 3 and r[:2] == ["api", "leva"]:
            if not self.autorizado():
                return self.responder(401, {"erro": "senha incorreta"})
            with trava:
                lista = carregar(ARQ_LEVA)
                novo = [x for x in lista if x["id"] != r[2]]
                if len(novo) == len(lista):
                    return self.responder(404, {"erro": "não encontrado"})
                salvar(novo, ARQ_LEVA)
            return self.responder(200, {"ok": True})
        self.alterar(True)


if __name__ == "__main__":
    os.makedirs(PASTA, exist_ok=True)
    servidor = ThreadingHTTPServer(("127.0.0.1", PORTA), Api)
    print(f"API da festa ouvindo em 127.0.0.1:{PORTA}", flush=True)
    servidor.serve_forever()
