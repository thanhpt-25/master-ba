// @trace scaffold
/** A rule of the domain was broken. `code` is stable and safe to show to API clients. */
export class DomainError extends Error {
  constructor(
    readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = 'DomainError';
  }
}
