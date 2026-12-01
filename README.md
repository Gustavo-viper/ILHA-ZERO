# Aniversário da Dona Rosália — app da festa

Tudo fica na pasta [`lista-compras-rosalia/`](lista-compras-rosalia/):

- `index.html`: app da organização, com a lista **Quem leva o quê**, anotações da organização e a lista de **Convidados** (presença).
- `convite.html`: convite para mandar aos convidados. Quando a pessoa toca em **Marcar presença**, ela aparece confirmada na lista de convidados. No mesmo convite, cada pessoa escreve o que vai levar.

A lista de presença e as anotações são guardadas por um servidor pequeno ([`servidor/rosalia_api.py`](servidor/rosalia_api.py), só Python, sem dependências).

## Instalar ou atualizar na VPS

```bash
cd /var/www/lista-rosalia && git pull
bash servidor/instalar.sh
```

No fim, o script mostra os links e a **senha da organização**, que é pedida uma vez na aba Convidados.
