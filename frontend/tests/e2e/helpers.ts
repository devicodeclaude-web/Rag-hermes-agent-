import type { Page } from '@playwright/test';

/** Thème : commande segmentée de trois radios natives, plus de menu déroulant. */
export async function setTheme(page: Page, theme: 'obsidian' | 'porcelain'): Promise<void> {
  const name = theme === 'obsidian' ? 'Sombre' : 'Clair';
  await page.getByRole('radiogroup', { name: 'Apparence' }).getByRole('radio', { name }).check();
}

/** Scénario de simulation : menu replié, puis radio, qui referme le menu. */
export async function setScenario(
  page: Page,
  scenario: 'answer' | 'abstention' | 'error',
): Promise<void> {
  const labels = {
    answer: 'Réponse fictive',
    abstention: 'Abstention fictive',
    error: 'Erreur fictive',
  } as const;
  await page.getByRole('button', { name: /Scénario de démonstration/ }).click();
  // `click` et non `check` : choisir une option referme le menu, donc l'élément
  // disparaît et `check` échouerait en revérifiant son état coché.
  await page
    .getByRole('radiogroup', { name: 'Scénario de démonstration' })
    .getByRole('radio', { name: labels[scenario] })
    .click();
  await page.getByRole('button', { name: /Scénario de démonstration/ }).waitFor();
}

/** Pose une question et attend que le tour correspondant soit rendu. */
export async function ask(page: Page, question: string): Promise<void> {
  await page.getByRole('textbox', { name: 'Votre question' }).fill(question);
  await page.getByRole('button', { name: 'Envoyer la question' }).click();
}
