# Assinatura de código do `AutoKeyPixel.exe`

**Problema:** o Smart App Control (Windows 11) bloqueia `.exe` sem assinatura de uma autoridade
certificadora do Microsoft Trusted Root Program. Não existe exceção por aplicativo; enviar
amostra à Microsoft não é um caminho documentado para o Smart App Control. A saída é assinar.

## Opções avaliadas (pesquisa de 03/12/2026)

| Opção | Custo | Elegível para o projeto? | Veredito |
|---|---|---|---|
| **SignPath Foundation** | Grátis | Licença MIT, repositório público: ok. Projeto precisa estar lançado, mantido e ter alguma reputação (avaliação manual). | **Recomendada** |
| Azure Artifact Signing (ex-Trusted Signing) | Pago (Azure) | **Não:** pessoa física só nos EUA/Canadá; organizações só nos países listados. Brasil fora. | Descartada |
| SSL.com IV/OV + eSigner (nuvem) | ~US$ 129/ano o certificado + eSigner a partir de US$ 15/mês | Sem restrição de país nas páginas, mas **não confirmado** para brasileiro; exige validação por documento | Plano B |
| Certificado OV/EV de outra CA | US$ 200–500/ano; chave obrigatoriamente em token/HSM | Depende da CA | Plano C |
| Autoassinado | Grátis | Não serve: o SAC exige CA confiável | Descartada |
| Enviar amostra à Microsoft | Grátis | Sem canal documentado para o SAC | Não resolve |

Fontes: documentação do Smart App Control e do Artifact Signing (Microsoft Learn), termos da
SignPath Foundation, páginas de preço da SSL.com.

## Como a integração funciona

1. `release.yml` chama `build.yml` com `sign: true` quando a variável `SIGNPATH_ORGANIZATION_ID`
   existe no repositório. Sem ela, nada muda: o build sai sem assinatura, como antes.
2. O `.exe` é gerado, enviado como artefato e submetido à SignPath
   (`signpath/github-action-submit-signing-request`). A SignPath confere que o build veio deste
   workflow, em runner hospedado do GitHub.
3. Cada release precisa de **aprovação manual** na SignPath (o job espera até 1 hora).
4. O `.exe` assinado substitui o original, a assinatura é conferida (`Get-AuthenticodeSignature`
   precisa dar `Valid`) e só então rodam o selftest, o `.zip` e a publicação do rascunho.
5. Pull requests nunca assinam (não têm acesso aos segredos).

O `.exe` agora também carrega nome do produto e versão (`packaging/windows/make_version_info.py`),
exigência da SignPath.

## O que o Fraga precisa fazer

1. **Aplicar** em <https://signpath.org/apply> (projeto: `bsfraga/autokey-pixel`, licença MIT).
   Antes, mesclar a seção "Política de assinatura" do README (a SignPath exige na página inicial)
   e ativar MFA na conta do GitHub.
2. Na SignPath, criar o projeto com slug `autokey-pixel`, o Trusted Build System **GitHub.com**
   vinculado ao projeto, e a *artifact configuration* abaixo como padrão. A política de
   assinatura `release-signing` (aprovação manual) já vem com a conta OSS.
3. Gerar um **API token** de um usuário com permissão de *submitter* nessa política.
4. No GitHub (Settings → Secrets and variables → Actions):
   - segredo `SIGNPATH_API_TOKEN`
   - variável `SIGNPATH_ORGANIZATION_ID`
   - (opcional) variáveis `SIGNPATH_PROJECT_SLUG` (padrão `autokey-pixel`) e
     `SIGNPATH_SIGNING_POLICY` (padrão `release-signing`)
5. Rodar o workflow **Release** (`workflow_dispatch`), aprovar a assinatura no painel da
   SignPath e baixar o rascunho para testar no Windows com o Smart App Control ligado.

Artifact configuration (XML, slug `initial` ou o padrão do projeto):

```xml
<artifact-configuration xmlns="http://signpath.io/artifact-configuration/v1">
  <zip-file>
    <pe-file path="AutoKeyPixel.exe">
      <authenticode-sign/>
    </pe-file>
  </zip-file>
</artifact-configuration>
```

## Riscos conhecidos

- **Projeto novo.** O repositório tem poucas semanas e 1 estrela; a SignPath avalia reputação e
  pode recusar ou pedir mais uso. Se recusar, o plano B é o SSL.com (IV + eSigner): a integração
  muda só o passo de assinatura.
- **PyInstaller `--onefile`.** O `.exe` extrai DLLs e `.pyd` para uma pasta temporária ao abrir.
  Se o Smart App Control também barrar esses arquivos extraídos (não assinados), assinar só o
  `.exe` externo não basta. Não dá para saber sem um certificado real; teste na primeira release
  assinada e, se falhar, passamos para `--onedir` assinando todos os binários.
- **Reputação.** Assinar resolve o Smart App Control; o SmartScreen ainda pode avisar até o
  certificado acumular reputação.
- **Publisher.** O certificado sai em nome da *SignPath Foundation*, não do projeto.

Quem for desbloquear já: Segurança do Windows → Controle de aplicativo e navegador → Smart App
Control → Desativado (hoje é possível reativar depois sem reinstalar o Windows).
