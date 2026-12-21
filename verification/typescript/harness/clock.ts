/**
 * The checker cannot read the host's clock, so a model that reaches code calling
 * Date.now() or new Date() installs this one: time is whatever the model says it is.
 * A model whose rule depends on time owns the instant in its own state and passes a reader.
 */

const HostDate = Date;

export const installClock = (now: () => number): void => {
  class ModelDate extends HostDate {
    constructor(...args: ConstructorParameters<DateConstructor> | []) {
      if (args.length === 0) super(now());
      else super(...(args as ConstructorParameters<DateConstructor>));
    }

    static override now(): number {
      return now();
    }
  }
  globalThis.Date = ModelDate as DateConstructor;
};
