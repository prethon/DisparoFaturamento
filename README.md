# Automação ERP -> WhatsApp Web (Portátil)

Projeto autocontido em Python com Playwright para acessar um ERP web sem API oficial, gerar/baixar um relatório em `.pdf`, validar o arquivo e enviá-lo para um grupo específico do WhatsApp via **WhatsApp Web** com sessão persistente local.

## Estrutura do Projeto

- `main.py`: Orquestrador principal com argumentos CLI (`--headless`, `--dry-run`, `--report-only`, `--wpp-login`, `--record-erp`).
- `src/config.py`: Caminhos relativos dinâmicos (`pathlib.Path`), carregamento de `.env` e `config/settings.yaml`, além da criação automática de pastas.
- `src/logger.py`: Log unificado em console e em `logs/automacao.log`.
- `src/erp_downloader.py`: Login em tela única, navegação, filtros configuráveis, download explícito (`expect_download`) e validação do PDF.
- `src/whatsapp_web_sender.py`: Contexto persistente em `.pw-session-wpp/`, busca pelo nome exato do grupo, anexo do PDF, legenda com `{data}` e `{arquivo}` e retry automático.
- `config/settings.example.yaml` e `.env.example`: Modelos de configuração.
- `run.sh` (Linux/macOS) e `run.bat` (Windows): Criam `.venv` local, instalam dependências, garantem o Chromium em `.pw-browsers/` e executam `main.py`.

---

## 1. Configuração Inicial

1. Copie os arquivos de exemplo:
   ```bash
   cp .env.example .env
   cp config/settings.example.yaml config/settings.yaml
   ```
2. Preencha `ERP_USERNAME` e `ERP_PASSWORD` no `.env`.
3. Edite `config/settings.yaml` com a URL do ERP, seletores, filtros do relatório e o nome exato do grupo no WhatsApp (`whatsapp.group_name`).

No Linux/macOS, dê permissão de execução ao `run.sh` na primeira vez:
```bash
chmod +x run.sh
```

---

## 2. Como ensinar o fluxo do ERP ao Playwright (`--record-erp`)

Se você ainda não sabe os seletores CSS dos campos de login, menus, filtros e botão de gerar PDF do seu ERP, execute o modo de gravação para o Playwright observar você fazendo o processo:

```bash
./run.sh --record-erp
# ou no Windows:
run.bat --record-erp
```

1. O navegador abrirá na URL configurada em `erp.url` junto com o painel **Playwright Inspector**.
2. Faça o login, navegue até os relatórios, preencha os filtros e clique para gerar o PDF normalmente.
3. Ao fechar o navegador, o script gravado será salvo em `logs/erp_gravado.py`.
4. Copie os seletores identificados (ex.: `input[name='...']`, `button:has-text('...')`) para `config/settings.yaml`.

---

## 3. Primeiro Login no WhatsApp Web (QR Code)

Antes de rodar em modo automático (`--headless`), faça o pareamento inicial em modo visível para salvar a sessão em `.pw-session-wpp/`:

```bash
./run.sh --wpp-login
# ou no Windows:
run.bat --wpp-login
```

Escaneie o QR Code com o celular. Se `whatsapp.group_name` já estiver configurado, o script também validará a abertura do grupo.

---

## 4. Execução

- **Fluxo completo (visível):**
  ```bash
  ./run.sh
  ```
- **Fluxo completo em segundo plano (`--headless`):**
  ```bash
  ./run.sh --headless
  ```
- **Simulação segura (`--dry-run`):** baixa o PDF, abre o WhatsApp Web, seleciona o grupo, anexa o arquivo e preenche a legenda, parando **antes** do clique final de envio:
  ```bash
  ./run.sh --dry-run
  ```
- **Somente baixar e validar o PDF do ERP (`--report-only`):**
  ```bash
  ./run.sh --report-only
  ```

Em caso de falha no ERP ou no WhatsApp Web, um screenshot é salvo automaticamente em `logs/` com timestamp para diagnóstico.

---

## 5. Portabilidade e Transferência para Outra Máquina

Como todos os caminhos são relativos à raiz do projeto e `PLAYWRIGHT_BROWSERS_PATH` aponta para `.pw-browsers/`, você pode copiar a pasta inteira para outro computador.

### Preparando para uso offline / outra máquina
- **Navegadores (`.pw-browsers/`):** Se a máquina de destino tiver acesso à internet, basta rodar `run.sh` ou `run.bat` que o Chromium será baixado automaticamente dentro de `.pw-browsers/`. Para uso **offline**, copie a pasta `.pw-browsers/` junto (desde que seja o mesmo sistema operacional e arquitetura; entre Windows e Linux/macOS é necessário rodar `playwright install chromium` no sistema de destino).
- **Ambiente virtual (`.venv/`):** Não copie `.venv/` entre sistemas operacionais diferentes (ou caminhos diferentes). Deixe o `run.sh`/`run.bat` recriar `.venv/` na máquina de destino.

### Cuidados ao copiar a sessão do WhatsApp Web (`.pw-session-wpp/`)
1. **Feche completamente o navegador/automação** antes de copiar a pasta `.pw-session-wpp/` para evitar arquivos corrompidos ou conflito de lockfiles (`SingletonLock`, `SingletonCookie`, `lockfile`).
2. Caso apareça erro de perfil em uso após copiar para outra máquina, verifique se não restaram arquivos `Singleton*` travando o perfil do Chromium.
3. **Atenção ao risco de sessão e bloqueio:** O WhatsApp Web monitora mudanças bruscas de dispositivo/IP e comportamento automatizado excessivo. Use intervalos moderados, evite disparos em massa e mantenha o pareamento exclusivo na máquina onde a automação vai rodar.
