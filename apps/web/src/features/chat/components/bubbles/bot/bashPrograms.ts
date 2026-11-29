import type { BashCommandDescription } from "./bashCommand";

/** How a program shows in its tool-call tile: a devicon logo, or the terminal glyph tinted to its brand. */
export interface BashProgramIcon {
  /** devicon class of the program's logo; null where devicon has none. */
  devicon: string | null;
  /** A brand logo that is black or white, drawn in zinc instead of its own colours so it reads on the dark tile. */
  monochrome?: boolean;
  /** Tile background, a brand tint at 20% like every other tool-call tile. */
  tile: string;
  /** Glyph colour when there is no devicon logo. */
  glyph: string;
}

const NODE: BashProgramIcon = {
  devicon: "devicon-nodejs-plain",
  tile: "bg-green-500/20",
  glyph: "text-green-400",
};
const NPM: BashProgramIcon = {
  devicon: "devicon-npm-plain",
  tile: "bg-red-500/20",
  glyph: "text-red-400",
};
const PNPM: BashProgramIcon = {
  devicon: "devicon-pnpm-plain",
  tile: "bg-amber-500/20",
  glyph: "text-amber-400",
};
const YARN: BashProgramIcon = {
  devicon: "devicon-yarn-original",
  tile: "bg-sky-500/20",
  glyph: "text-sky-400",
};
const BUN: BashProgramIcon = {
  devicon: "devicon-bun-plain",
  tile: "bg-orange-200/20",
  glyph: "text-orange-200",
};
const DENO: BashProgramIcon = {
  devicon: "devicon-denojs-original",
  monochrome: true,
  tile: "bg-zinc-500/20",
  glyph: "text-zinc-300",
};
const PYTHON: BashProgramIcon = {
  devicon: "devicon-python-plain",
  tile: "bg-yellow-500/20",
  glyph: "text-yellow-400",
};
const PYTEST: BashProgramIcon = {
  devicon: "devicon-pytest-plain",
  tile: "bg-sky-500/20",
  glyph: "text-sky-400",
};
const RUBY: BashProgramIcon = {
  devicon: "devicon-ruby-plain",
  tile: "bg-red-500/20",
  glyph: "text-red-400",
};
const GO: BashProgramIcon = {
  devicon: "devicon-go-plain",
  tile: "bg-cyan-500/20",
  glyph: "text-cyan-400",
};
const RUST: BashProgramIcon = {
  devicon: "devicon-rust-original",
  monochrome: true,
  tile: "bg-orange-500/20",
  glyph: "text-orange-400",
};
const JAVA: BashProgramIcon = {
  devicon: "devicon-java-plain",
  tile: "bg-red-500/20",
  glyph: "text-red-400",
};
const MAVEN: BashProgramIcon = {
  devicon: "devicon-maven-plain",
  tile: "bg-rose-500/20",
  glyph: "text-rose-400",
};
const GRADLE: BashProgramIcon = {
  devicon: "devicon-gradle-original",
  tile: "bg-teal-500/20",
  glyph: "text-teal-400",
};
const PHP: BashProgramIcon = {
  devicon: "devicon-php-plain",
  tile: "bg-indigo-500/20",
  glyph: "text-indigo-400",
};
const COMPOSER: BashProgramIcon = {
  devicon: "devicon-composer-line",
  tile: "bg-amber-500/20",
  glyph: "text-amber-400",
};
const DOTNET: BashProgramIcon = {
  devicon: "devicon-dotnetcore-plain",
  tile: "bg-violet-500/20",
  glyph: "text-violet-400",
};
const GIT: BashProgramIcon = {
  devicon: "devicon-git-plain",
  tile: "bg-orange-500/20",
  glyph: "text-orange-400",
};
const GITHUB: BashProgramIcon = {
  devicon: "devicon-github-original",
  monochrome: true,
  tile: "bg-zinc-500/20",
  glyph: "text-zinc-300",
};
const DOCKER: BashProgramIcon = {
  devicon: "devicon-docker-plain",
  tile: "bg-sky-500/20",
  glyph: "text-sky-400",
};
const KUBERNETES: BashProgramIcon = {
  devicon: "devicon-kubernetes-plain",
  tile: "bg-blue-500/20",
  glyph: "text-blue-400",
};
const HELM: BashProgramIcon = {
  devicon: "devicon-helm-original",
  tile: "bg-sky-500/20",
  glyph: "text-sky-400",
};
const TERRAFORM: BashProgramIcon = {
  devicon: "devicon-terraform-plain",
  tile: "bg-violet-500/20",
  glyph: "text-violet-400",
};
const AWS: BashProgramIcon = {
  devicon: "devicon-amazonwebservices-plain",
  tile: "bg-amber-500/20",
  glyph: "text-amber-400",
};
const GOOGLE_CLOUD: BashProgramIcon = {
  devicon: "devicon-googlecloud-plain",
  tile: "bg-blue-500/20",
  glyph: "text-blue-400",
};
const AZURE: BashProgramIcon = {
  devicon: "devicon-azure-plain",
  tile: "bg-blue-500/20",
  glyph: "text-blue-400",
};
const CURL: BashProgramIcon = {
  devicon: null,
  tile: "bg-sky-500/20",
  glyph: "text-sky-400",
};
const WGET: BashProgramIcon = {
  devicon: null,
  tile: "bg-emerald-500/20",
  glyph: "text-emerald-400",
};
const JQ: BashProgramIcon = {
  devicon: null,
  tile: "bg-cyan-500/20",
  glyph: "text-cyan-400",
};
const MAKE: BashProgramIcon = {
  devicon: null,
  tile: "bg-amber-500/20",
  glyph: "text-amber-400",
};
const FFMPEG: BashProgramIcon = {
  devicon: null,
  tile: "bg-green-500/20",
  glyph: "text-green-400",
};
const POSTGRES: BashProgramIcon = {
  devicon: "devicon-postgresql-plain",
  tile: "bg-sky-500/20",
  glyph: "text-sky-400",
};
const MYSQL: BashProgramIcon = {
  devicon: "devicon-mysql-original",
  tile: "bg-cyan-500/20",
  glyph: "text-cyan-400",
};
const REDIS: BashProgramIcon = {
  devicon: "devicon-redis-plain",
  tile: "bg-red-500/20",
  glyph: "text-red-400",
};
const MONGODB: BashProgramIcon = {
  devicon: "devicon-mongodb-plain",
  tile: "bg-green-500/20",
  glyph: "text-green-400",
};
const SQLITE: BashProgramIcon = {
  devicon: "devicon-sqlite-plain",
  tile: "bg-sky-500/20",
  glyph: "text-sky-400",
};
const HOMEBREW: BashProgramIcon = {
  devicon: "devicon-homebrew-plain",
  tile: "bg-amber-500/20",
  glyph: "text-amber-400",
};
const DEBIAN: BashProgramIcon = {
  devicon: "devicon-debian-plain",
  tile: "bg-rose-500/20",
  glyph: "text-rose-400",
};
const VERCEL: BashProgramIcon = {
  devicon: "devicon-vercel-original",
  monochrome: true,
  tile: "bg-zinc-500/20",
  glyph: "text-zinc-300",
};
const CLOUDFLARE: BashProgramIcon = {
  devicon: "devicon-cloudflare-plain",
  tile: "bg-orange-500/20",
  glyph: "text-orange-400",
};
const FLY: BashProgramIcon = {
  devicon: null,
  tile: "bg-violet-500/20",
  glyph: "text-violet-400",
};
const SUPABASE: BashProgramIcon = {
  devicon: "devicon-supabase-plain",
  tile: "bg-emerald-500/20",
  glyph: "text-emerald-400",
};
const STRIPE: BashProgramIcon = {
  devicon: null,
  tile: "bg-indigo-500/20",
  glyph: "text-indigo-400",
};
const HEROKU: BashProgramIcon = {
  devicon: "devicon-heroku-original",
  tile: "bg-violet-500/20",
  glyph: "text-violet-400",
};
const RAILWAY: BashProgramIcon = {
  devicon: "devicon-railway-original",
  monochrome: true,
  tile: "bg-zinc-500/20",
  glyph: "text-zinc-300",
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
  description: BashCommandDescription,
): BashProgramIcon | null {
  const { iconProgram, program } = description;
  return (
    (iconProgram && BASH_PROGRAM_ICONS[iconProgram]) ||
    (program && BASH_PROGRAM_ICONS[program]) ||
    null
  );
}
