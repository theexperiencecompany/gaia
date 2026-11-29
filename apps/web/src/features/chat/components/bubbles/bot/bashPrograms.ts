/** The semantic colour a program's tile is tinted with; HeroUI's `color` scale, which a brand hue maps onto. */
export type BashProgramTone =
  | "accent"
  | "success"
  | "warning"
  | "danger"
  | "default";

/** How a program shows in its tool-call tile: a devicon logo, or the terminal glyph, on a tinted tile. */
export interface BashProgramIcon {
  /** devicon class of the program's logo; null where devicon has none. */
  devicon: string | null;
  /** A brand logo that is black or white, drawn in zinc instead of its own colours so it reads on the dark tile. */
  monochrome?: boolean;
  /** Tile tint and, without a devicon logo, the glyph's colour. */
  tone: BashProgramTone;
}

const NODE: BashProgramIcon = {
  devicon: "devicon-nodejs-plain",
  tone: "success",
};
const NPM: BashProgramIcon = {
  devicon: "devicon-npm-plain",
  tone: "danger",
};
const PNPM: BashProgramIcon = {
  devicon: "devicon-pnpm-plain",
  tone: "warning",
};
const YARN: BashProgramIcon = {
  devicon: "devicon-yarn-original",
  tone: "accent",
};
const BUN: BashProgramIcon = {
  devicon: "devicon-bun-plain",
  tone: "warning",
};
const DENO: BashProgramIcon = {
  devicon: "devicon-denojs-original",
  monochrome: true,
  tone: "default",
};
const PYTHON: BashProgramIcon = {
  devicon: "devicon-python-plain",
  tone: "warning",
};
const PYTEST: BashProgramIcon = {
  devicon: "devicon-pytest-plain",
  tone: "accent",
};
const RUBY: BashProgramIcon = {
  devicon: "devicon-ruby-plain",
  tone: "danger",
};
const GO: BashProgramIcon = {
  devicon: "devicon-go-plain",
  tone: "accent",
};
const RUST: BashProgramIcon = {
  devicon: "devicon-rust-original",
  monochrome: true,
  tone: "warning",
};
const JAVA: BashProgramIcon = {
  devicon: "devicon-java-plain",
  tone: "danger",
};
const MAVEN: BashProgramIcon = {
  devicon: "devicon-maven-plain",
  tone: "danger",
};
const GRADLE: BashProgramIcon = {
  devicon: "devicon-gradle-original",
  tone: "success",
};
const PHP: BashProgramIcon = {
  devicon: "devicon-php-plain",
  tone: "accent",
};
const COMPOSER: BashProgramIcon = {
  devicon: "devicon-composer-line",
  tone: "warning",
};
const DOTNET: BashProgramIcon = {
  devicon: "devicon-dotnetcore-plain",
  tone: "accent",
};
const GIT: BashProgramIcon = {
  devicon: "devicon-git-plain",
  tone: "warning",
};
const GITHUB: BashProgramIcon = {
  devicon: "devicon-github-original",
  monochrome: true,
  tone: "default",
};
const DOCKER: BashProgramIcon = {
  devicon: "devicon-docker-plain",
  tone: "accent",
};
const KUBERNETES: BashProgramIcon = {
  devicon: "devicon-kubernetes-plain",
  tone: "accent",
};
const HELM: BashProgramIcon = {
  devicon: "devicon-helm-original",
  tone: "accent",
};
const TERRAFORM: BashProgramIcon = {
  devicon: "devicon-terraform-plain",
  tone: "accent",
};
const AWS: BashProgramIcon = {
  devicon: "devicon-amazonwebservices-plain",
  tone: "warning",
};
const GOOGLE_CLOUD: BashProgramIcon = {
  devicon: "devicon-googlecloud-plain",
  tone: "accent",
};
const AZURE: BashProgramIcon = {
  devicon: "devicon-azure-plain",
  tone: "accent",
};
const CURL: BashProgramIcon = {
  devicon: null,
  tone: "accent",
};
const WGET: BashProgramIcon = {
  devicon: null,
  tone: "success",
};
const JQ: BashProgramIcon = {
  devicon: null,
  tone: "accent",
};
const MAKE: BashProgramIcon = {
  devicon: null,
  tone: "warning",
};
const FFMPEG: BashProgramIcon = {
  devicon: null,
  tone: "success",
};
const POSTGRES: BashProgramIcon = {
  devicon: "devicon-postgresql-plain",
  tone: "accent",
};
const MYSQL: BashProgramIcon = {
  devicon: "devicon-mysql-original",
  tone: "accent",
};
const REDIS: BashProgramIcon = {
  devicon: "devicon-redis-plain",
  tone: "danger",
};
const MONGODB: BashProgramIcon = {
  devicon: "devicon-mongodb-plain",
  tone: "success",
};
const SQLITE: BashProgramIcon = {
  devicon: "devicon-sqlite-plain",
  tone: "accent",
};
const HOMEBREW: BashProgramIcon = {
  devicon: "devicon-homebrew-plain",
  tone: "warning",
};
const DEBIAN: BashProgramIcon = {
  devicon: "devicon-debian-plain",
  tone: "danger",
};
const VERCEL: BashProgramIcon = {
  devicon: "devicon-vercel-original",
  monochrome: true,
  tone: "default",
};
const CLOUDFLARE: BashProgramIcon = {
  devicon: "devicon-cloudflare-plain",
  tone: "warning",
};
const FLY: BashProgramIcon = {
  devicon: null,
  tone: "accent",
};
const SUPABASE: BashProgramIcon = {
  devicon: "devicon-supabase-plain",
  tone: "success",
};
const STRIPE: BashProgramIcon = {
  devicon: null,
  tone: "accent",
};
const HEROKU: BashProgramIcon = {
  devicon: "devicon-heroku-original",
  tone: "accent",
};
const RAILWAY: BashProgramIcon = {
  devicon: "devicon-railway-original",
  monochrome: true,
  tone: "default",
};

/** The one table from a program to its tile; a program not here keeps the terminal icon. */
export const BASH_PROGRAM_ICONS: Readonly<Record<string, BashProgramIcon>> = {
  node: NODE,
  nodejs: NODE,
  npx: NODE,
  npm: NPM,
  pnpm: PNPM,
  pnpx: PNPM,
  yarn: YARN,
  bun: BUN,
  bunx: BUN,
  deno: DENO,
  python: PYTHON,
  python3: PYTHON,
  pip: PYTHON,
  pip3: PYTHON,
  uv: PYTHON,
  uvx: PYTHON,
  pytest: PYTEST,
  ruby: RUBY,
  gem: RUBY,
  bundle: RUBY,
  rails: RUBY,
  go: GO,
  cargo: RUST,
  rustc: RUST,
  rustup: RUST,
  java: JAVA,
  javac: JAVA,
  mvn: MAVEN,
  gradle: GRADLE,
  gradlew: GRADLE,
  php: PHP,
  composer: COMPOSER,
  dotnet: DOTNET,
  git: GIT,
  gh: GITHUB,
  docker: DOCKER,
  "docker-compose": DOCKER,
  kubectl: KUBERNETES,
  helm: HELM,
  terraform: TERRAFORM,
  tofu: TERRAFORM,
  aws: AWS,
  gcloud: GOOGLE_CLOUD,
  az: AZURE,
  curl: CURL,
  wget: WGET,
  jq: JQ,
  make: MAKE,
  ffmpeg: FFMPEG,
  psql: POSTGRES,
  mysql: MYSQL,
  "redis-cli": REDIS,
  mongosh: MONGODB,
  sqlite3: SQLITE,
  brew: HOMEBREW,
  apt: DEBIAN,
  "apt-get": DEBIAN,
  vercel: VERCEL,
  wrangler: CLOUDFLARE,
  flyctl: FLY,
  fly: FLY,
  supabase: SUPABASE,
  stripe: STRIPE,
  heroku: HEROKU,
  railway: RAILWAY,
};

/** The tile for a command: the tool a launcher starts if that has one, else the launcher or program itself. */
export function bashProgramIcon(
  iconProgram: string | null | undefined,
  program: string | null | undefined,
): BashProgramIcon | null {
  return (
    (iconProgram && BASH_PROGRAM_ICONS[iconProgram]) ||
    (program && BASH_PROGRAM_ICONS[program]) ||
    null
  );
}
