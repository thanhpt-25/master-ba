"""Spec 47 section 6.4: the public surface of a source file."""

from pathlib import Path

import pytest

from masterba.impl.stack import STACKS_DIR
from masterba.impl.surface import surface

SERVICE = """// @trace DOC-DETAIL_DESIGN-0001#item.1
import { Thing } from './thing';

/** Why this exists: don't show it. */
interface Options { limit: number }
const helper = (a: string) => a.replace(/['"{]/g, '}');

@Injectable()
export class RegisterService {
  private readonly cache = new Map<string, { a: string }>();
  readonly name = `x ${helper(`{`)} }`;

  constructor(private readonly things: Things, @Inject(CLOCK) readonly clock: Clock) {}

  @Get(':id')
  async find(@Param('id') id: string): Promise<{ id: string; note?: string }> {
    if (id === '}') { return { id }; }
    return { id: helper(id) };
  }

  onChange = (value: string): void => {
    this.cache.clear();
  };

  private secret(): string { return 'no'; }
  #hidden() { return 1; }
}

export const total = (rows: number[]): number => rows.reduce((a, b) => a + b, 0);
export type Kind = 'a' | 'b';
export * from './other';
function internal() { return 1; }
"""


def test_a_typescript_file_keeps_its_signatures_and_loses_its_bodies() -> None:
    text = surface("backend/src/a/register.service.ts", SERVICE)
    assert text is not None
    for kept in (
        "interface Options { limit: number }",
        "@Injectable()\nexport class RegisterService {",
        "constructor(private readonly things: Things, @Inject(CLOCK) readonly clock: Clock);",
        "@Get(':id')\n  async find("
        "@Param('id') id: string): Promise<{ id: string; note?: string }>;",
        "onChange = (value: string): void => …;",
        "export const total = (rows: number[]): number => …;",
        "export type Kind = 'a' | 'b';",
        "export * from './other';",
    ):
        assert kept in text, text
    for gone in ("import ", "Why this exists", "private readonly cache", "secret", "hidden"):
        assert gone not in text
    assert "return" not in text and "internal" not in text and "reduce" not in text


def test_a_screen_keeps_its_props() -> None:
    source = (
        "interface Props { api: ApiClient }\n"
        "export function Page({ api }: Props) {\n"
        "  return <p title={`a`}>It's {api.name} / {1}</p>;\n}\n"
    )
    assert surface("frontend/src/a/Page.tsx", source) == (
        "interface Props { api: ApiClient }\nexport function Page({ api }: Props);"
    )


def test_a_python_file_keeps_signatures_fields_and_routes() -> None:
    source = (
        "import os\nrouter = APIRouter(prefix='/a')\n_key = 'x'\n\n"
        "@dataclass(frozen=True)\nclass Order(Base):\n    '''Text.'''\n    id: str\n"
        "    def total(self, tax: int = 0) -> int:\n        return 1\n"
        "    def _inner(self) -> None:\n        pass\n\n"
        "@router.get('/x')\nasync def show(id: str) -> Order:\n    return Order(id)\n\n"
        "class Empty(Exception):\n    pass\n"
    )
    assert surface("backend/app/a/api.py", source) == (
        "router = APIRouter(prefix='/a')\n"
        "@dataclass(frozen=True)\nclass Order(Base):\n    id: str\n"
        "    def total(self, tax: int=0) -> int: ...\n"
        "@router.get('/x')\nasync def show(id: str) -> Order: ...\n"
        "class Empty(Exception):\n    ..."
    )


@pytest.mark.parametrize(
    ("path", "source"),
    [
        ("a.ts", "export class A {\n  go() {\n"),
        ("a.ts", "export const a = `open;\n"),
        ("a.ts", "/* open\nexport const a = 1;\n"),
        ("a.py", "def broken(:\n"),
    ],
)
def test_a_file_that_cannot_be_read_is_not_guessed(path: str, source: str) -> None:
    assert surface(path, source) is None


def test_files_without_a_surface() -> None:
    assert surface("a.css", ".a {}") == ""
    assert surface("src/vite-env.d.ts", "declare const a: string;") == ""
    assert surface("src/main.ts", "import './x';\nvoid start();\n") == ""


def test_every_scaffold_file_has_a_surface_that_is_much_shorter() -> None:
    files = [
        p
        for p in Path(STACKS_DIR).glob("*/scaffold/**/*")
        if p.suffix in (".ts", ".tsx", ".py")
        and not {"node_modules", ".vite-cache", "test", "tests"} & set(p.parts)
        and ".test." not in p.name
    ]
    assert len(files) > 40
    full = shown = 0
    for path in files:
        source = path.read_text(encoding="utf-8")
        text = surface(path.name, source)
        assert text is not None, path
        full += len(source)
        shown += len(text)
    assert shown < full * 0.5


def test_a_class_head_wrapped_over_lines_is_read() -> None:
    """prettier puts the `{` of a long `implements` on a line of its own."""
    shown = surface(
        "backend/src/a/x.ts",
        "@Injectable()\n"
        "export class TypeOrmUserRepository\n"
        "  implements\n"
        "    EntitySubscriberInterface<UserRecord>,\n"
        "    OnModuleInit\n"
        "{\n"
        "  constructor(@InjectRepository(UserRecord) private readonly rows: Rows) {}\n"
        "  onModuleInit(): void {\n    this.secret();\n  }\n"
        "}\n",
    )
    assert shown is not None
    assert "OnModuleInit" in shown and "onModuleInit(): void;" in shown
    assert "this.secret" not in shown


def test_the_arrow_of_a_return_type_does_not_end_a_class() -> None:
    source = """export class ApiClient {
  onSessionEnd(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
  options(): () => { id: string } {
    return () => ({ id: 'x' });
  }
  pick<T = string>(a: T): () => T { return () => a; }
  listDepartments(): Promise<Department[]> {
    return this.request('GET', '/departments');
  }
}
export function later(run: () => void): () => void { return run; }
export const total = (rows: number[]): number => rows.length;
"""
    text = surface("client.ts", source)
    assert text is not None
    for line in (
        "onSessionEnd(listener: () => void): () => void;",
        "options(): () => { id: string };",
        "pick<T = string>(a: T): () => T;",
        "listDepartments(): Promise<Department[]>;",
        "export function later(run: () => void): () => void;",
        "export const total = (rows: number[]): number => …;",
    ):
        assert line in text
    assert "this." not in text
