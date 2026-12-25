// @trace scaffold:identity
/** Calls the backend; the token is kept in memory only and sent as a bearer header. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export interface LoginResult {
  accessToken: string;
  roles: string[];
}

export class ApiClient {
  private token: string | null = null;
  /** The roles of the signed-in user, for the menu; the backend checks every request itself. */
  roles: string[] = [];

  constructor(
    private readonly baseUrl: string,
    private readonly fetchFn: typeof fetch = (...args) => fetch(...args),
  ) {}

  get signedIn(): boolean {
    return this.token !== null;
  }

  signOut(): void {
    this.token = null;
    this.roles = [];
  }

  async login(loginId: string, password: string): Promise<LoginResult> {
    const result = await this.request<LoginResult>('POST', '/auth/login', { loginId, password });
    this.token = result.accessToken;
    this.roles = result.roles;
    return result;
  }

  request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (this.token) {
      headers.Authorization = `Bearer ${this.token}`;
    }
    return this.fetchFn(`${this.baseUrl}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    }).then(async (response) => {
      if (!response.ok) {
        throw new ApiError(response.status, response.statusText);
      }
      return (await response.json()) as T;
    });
  }
}
