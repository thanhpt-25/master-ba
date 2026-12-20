// @trace scaffold:identity
import { expect, test } from '@playwright/test';

test('SCAFFOLD an administrator signs in and out', async ({ page }) => {
  await page.clock.install({ time: new Date() });
  await page.goto('/');
  await page.getByLabel('ログインID').fill(process.env.ADMIN_LOGIN_ID ?? 'admin');
  await page.getByLabel('パスワード').fill(process.env.ADMIN_PASSWORD ?? '');
  await page.getByRole('button', { name: 'ログイン' }).click();
  await expect(page.getByRole('heading', { name: 'メニュー' })).toBeVisible();
  await page.getByRole('button', { name: 'ログアウト' }).click();
  await expect(page.getByRole('heading', { name: 'ログイン' })).toBeVisible();
});
