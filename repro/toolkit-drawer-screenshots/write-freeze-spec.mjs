// Writes zz-freeze.spec.ts: the drawer spec's screenshots, with the slide held at a fractional offset first.
import { writeFileSync } from 'node:fs';
writeFileSync(process.argv[2] + '/src/Toolkit/kits/daisyui-5/drawer/tests/zz-freeze.spec.ts', `
import { expect, test } from '../../../../assets/test/browser/fixtures';
const offsets = (process.env.OFFSETS ?? '0,-20.25,-20.5,-20.75').split(',').map(Number);
for (const [example, trigger] of [['collapsible-icon-only-sidebar', 'open sidebar'], ['default', 'Open drawer'], ['navbar-menu-for-desktop-and-drawer-for-mobile', 'open sidebar']])
for (const offset of offsets)
test(\`freeze \${example} at \${offset}px\`, async ({ page, gotoExample }) => {
    await gotoExample('daisyui-5/drawer/' + example, { theme: 'light' });
    await page.addStyleTag({ content: '.drawer-side > :not(.drawer-overlay) { transition: none !important; } .freeze { translate: ' + offset + 'px 0 !important; }' });
    await page.locator('.drawer-side > :not(.drawer-overlay)').evaluate((panel) => panel.classList.add('freeze'));
    await page.getByRole('button', { name: trigger }).click();
    await page.mouse.move(5, 595);
    await page.locator('.drawer-side').evaluate((side) => Promise.all(side.getAnimations({ subtree: true }).map((a) => a.finished)));
    await page.waitForTimeout(300);
    await page.locator('.drawer-side > :not(.drawer-overlay)').evaluate((panel) => panel.classList.remove('freeze'));
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
    await expect(page).toHaveScreenshot(['daisyui-5', 'drawer', 'tests', 'screenshots', example + '-open-light.png'], { fullPage: true });
});
`);
