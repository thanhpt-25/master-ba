// @trace scaffold
import { expect, test as base } from '@playwright/test';

// The system under test and this runner may run on a moved clock (libfaketime, spec 45
// section 6) while the browser keeps the real time. Every page of a test starts at the
// runner's time and the time then runs on. Tests import `test` and `expect` from here.
export const test = base.extend({
  context: async ({ context }, use) => {
    const probe = await context.newPage();
    const browserNow = await probe.evaluate(() => Date.now());
    await probe.close();
    const offset = Date.now() - browserNow;
    await context.addInitScript((shift: number) => {
      const Real = Date;
      class Shifted extends Real {
        constructor(...args: unknown[]) {
          super(...((args.length === 0 ? [Real.now() + shift] : args) as [number]));
        }
        static now(): number {
          return Real.now() + shift;
        }
      }
      (window as unknown as { Date: DateConstructor }).Date = Shifted as unknown as DateConstructor;
    }, offset);
    await use(context);
  },
});

export { expect };
