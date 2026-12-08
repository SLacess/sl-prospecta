import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

import { prepararPainel } from "./api-falsa";

// ADR 0020: a chave "Envio automático" nasce desligada e só um admin liga ou desliga.
async function semViolacoes(page: Page) {
  const resultado = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  expect(resultado.violations, JSON.stringify(resultado.violations, null, 2)).toEqual([]);
}

test("admin liga o envio automático depois de confirmar e depois desliga", async ({ page }) => {
  const api = await prepararPainel(page, { papel: "admin" });
  await page.goto("/caixas-envio");
  const secao = page.getByRole("region", { name: "Envio automático" });
  await expect(secao.getByText("Desligado", { exact: true })).toBeVisible();
  await expect(secao.getByText(/Próxima janela de envio/)).toBeVisible();
  await semViolacoes(page);

  await secao.getByRole("button", { name: "Ligar envio automático" }).click();
  // Confirmação antes de ligar: deixa claro que mensagens já aprovadas vão sair
  const confirmar = secao.getByRole("button", { name: "Sim, ligar" });
  await expect(confirmar).toBeFocused();
  await expect(secao.getByText(/3 mensagem\(ns\) já aprovada\(s\) começam a sair/)).toBeVisible();
  await semViolacoes(page);
  await confirmar.click();

  await expect(secao.getByText("Ligado", { exact: true })).toBeVisible();
  await expect(secao.getByRole("status")).toHaveText("Envio automático ligado.");
  await expect(secao.getByText(/por Marcos/)).toBeVisible();
  const desligar = secao.getByRole("button", { name: "Desligar envio automático" });
  await expect(desligar).toBeFocused();

  await desligar.click();
  await expect(secao.getByText("Desligado", { exact: true })).toBeVisible();
  expect(api.trocasEnvioAutomatico).toEqual([true, false]);
});

test("cancelar a confirmação não liga nada", async ({ page }) => {
  const api = await prepararPainel(page, { papel: "admin" });
  await page.goto("/caixas-envio");
  const secao = page.getByRole("region", { name: "Envio automático" });
  await secao.getByRole("button", { name: "Ligar envio automático" }).click();
  await secao.getByRole("button", { name: "Cancelar" }).click();
  await expect(secao.getByRole("button", { name: "Ligar envio automático" })).toBeFocused();
  expect(api.trocasEnvioAutomatico).toEqual([]);
});

test("vendedor vê a situação mas não tem o botão", async ({ page }) => {
  await prepararPainel(page, { papel: "vendedor" });
  await page.goto("/caixas-envio");
  const secao = page.getByRole("region", { name: "Envio automático" });
  await expect(secao.getByText("Desligado", { exact: true })).toBeVisible();
  await expect(secao.getByText("Só administradores ligam ou desligam o envio automático.")).toBeVisible();
  await expect(secao.getByRole("button")).toHaveCount(0);
});

test("Caixa de Aprovação avisa que aprovar não envia quando a chave está desligada", async ({ page }) => {
  await prepararPainel(page);
  await page.goto("/caixa-aprovacao");
  await expect(page.getByText("Envio automático: Desligado.")).toBeVisible();
  await expect(page.getByText(/Aprovar não envia/)).toBeVisible();
  await expect(page.getByRole("link", { name: "Ver envio automático" })).toHaveAttribute(
    "href",
    "/caixas-envio#envio-automatico",
  );
  await semViolacoes(page);
});

test("Caixa de Aprovação avisa quando as aprovadas saem sozinhas", async ({ page }) => {
  await prepararPainel(page, { envioAutomaticoLigado: true });
  await page.goto("/caixa-aprovacao");
  await expect(page.getByText("Envio automático: Ligado.")).toBeVisible();
  await expect(page.getByText(/Aprovadas saem sozinhas/)).toBeVisible();
  await expect(page.getByText("3 aprovada(s) aguardando envio.", { exact: false })).toBeVisible();
});
