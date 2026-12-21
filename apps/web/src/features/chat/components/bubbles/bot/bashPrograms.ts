/** How a program shows in its tool-call tile: a devicon logo, or the terminal glyph, on a tile tinted in the program's brand colour. */
export interface BashProgramIcon {
  /** devicon class of the program's logo; null where devicon has none. */
  devicon: string | null;
  /** A brand logo that is black or white, drawn in zinc instead of its own colours so it reads on the dark tile. */
  monochrome?: boolean;
  /** The program's brand colour as a hex: the tile's tint and, without a devicon logo, the glyph's colour. */
  brand: string;
}

const NODE: BashProgramIcon = {
  devicon: "devicon-nodejs-plain",
  brand: "#5FA04E",
};
const NPM: BashProgramIcon = {
  devicon: "devicon-npm-plain",
  brand: "#CB3837",
};
const PNPM: BashProgramIcon = {
  devicon: "devicon-pnpm-plain",
  brand: "#F9AD00",
};
const YARN: BashProgramIcon = {
  devicon: "devicon-yarn-original",
  brand: "#2C8EBB",
};
const BUN: BashProgramIcon = {
  devicon: "devicon-bun-plain",
  brand: "#FBF0DF",
};
const DENO: BashProgramIcon = {
  devicon: "devicon-denojs-original",
  monochrome: true,
  brand: "#E4E4E7",
};
const PYTHON: BashProgramIcon = {
  devicon: "devicon-python-plain",
  brand: "#3776AB",
};
const PYTEST: BashProgramIcon = {
  devicon: "devicon-pytest-plain",
  brand: "#0A9EDC",
};
const RUBY: BashProgramIcon = {
  devicon: "devicon-ruby-plain",
  brand: "#CC342D",
};
const GO: BashProgramIcon = {
  devicon: "devicon-go-plain",
  brand: "#00ADD8",
};
const RUST: BashProgramIcon = {
  devicon: "devicon-rust-original",
  monochrome: true,
  brand: "#DEA584",
};
const JAVA: BashProgramIcon = {
  devicon: "devicon-java-plain",
  brand: "#E76F00",
};
const MAVEN: BashProgramIcon = {
  devicon: "devicon-maven-plain",
  brand: "#C71A36",
};
const GRADLE: BashProgramIcon = {
  devicon: "devicon-gradle-original",
  brand: "#1BA8CB",
};
const PHP: BashProgramIcon = {
  devicon: "devicon-php-plain",
  brand: "#777BB4",
};
const COMPOSER: BashProgramIcon = {
  devicon: "devicon-composer-line",
  brand: "#A66A3F",
};
const DOTNET: BashProgramIcon = {
  devicon: "devicon-dotnetcore-plain",
  brand: "#512BD4",
};
const GIT: BashProgramIcon = {
  devicon: "devicon-git-plain",
  brand: "#F05032",
};
const GITHUB: BashProgramIcon = {
  devicon: "devicon-github-original",
  monochrome: true,
  brand: "#E4E4E7",
};
const DOCKER: BashProgramIcon = {
  devicon: "devicon-docker-plain",
  brand: "#2496ED",
};
const KUBERNETES: BashProgramIcon = {
  devicon: "devicon-kubernetes-plain",
  brand: "#326CE5",
};
const HELM: BashProgramIcon = {
  devicon: "devicon-helm-original",
  brand: "#4F5BD5",
};
const TERRAFORM: BashProgramIcon = {
  devicon: "devicon-terraform-plain",
  brand: "#844FBA",
};
const AWS: BashProgramIcon = {
  devicon: "devicon-amazonwebservices-plain",
  brand: "#FF9900",
};
const GOOGLE_CLOUD: BashProgramIcon = {
  devicon: "devicon-googlecloud-plain",
  brand: "#4285F4",
};
const AZURE: BashProgramIcon = {
  devicon: "devicon-azure-plain",
  brand: "#0078D4",
};
const CURL: BashProgramIcon = {
  devicon: null,
  brand: "#4FA3D8",
};
const WGET: BashProgramIcon = {
  devicon: null,
  brand: "#4CAF50",
};
const JQ: BashProgramIcon = {
  devicon: null,
  brand: "#E0486E",
};
const MAKE: BashProgramIcon = {
  devicon: null,
  brand: "#F5A623",
};
const FFMPEG: BashProgramIcon = {
  devicon: null,
  brand: "#2EA043",
};
const POSTGRES: BashProgramIcon = {
  devicon: "devicon-postgresql-plain",
  brand: "#336791",
};
const MYSQL: BashProgramIcon = {
  devicon: "devicon-mysql-original",
  brand: "#4479A1",
};
const REDIS: BashProgramIcon = {
  devicon: "devicon-redis-plain",
  brand: "#DC382D",
};
const MONGODB: BashProgramIcon = {
  devicon: "devicon-mongodb-plain",
  brand: "#47A248",
};
const SQLITE: BashProgramIcon = {
  devicon: "devicon-sqlite-plain",
  brand: "#0F80CC",
};
const HOMEBREW: BashProgramIcon = {
  devicon: "devicon-homebrew-plain",
  brand: "#FBB040",
};
const DEBIAN: BashProgramIcon = {
  devicon: "devicon-debian-plain",
  brand: "#D70A53",
};
const VERCEL: BashProgramIcon = {
  devicon: "devicon-vercel-original",
  monochrome: true,
  brand: "#E4E4E7",
};
const CLOUDFLARE: BashProgramIcon = {
  devicon: "devicon-cloudflare-plain",
  brand: "#F38020",
};
const FLY: BashProgramIcon = {
  devicon: null,
  brand: "#8B5CF6",
};
const SUPABASE: BashProgramIcon = {
  devicon: "devicon-supabase-plain",
  brand: "#3ECF8E",
};
const STRIPE: BashProgramIcon = {
  devicon: null,
  brand: "#635BFF",
};
const HEROKU: BashProgramIcon = {
  devicon: "devicon-heroku-original",
  brand: "#79589F",
};
const RAILWAY: BashProgramIcon = {
  devicon: "devicon-railway-original",
  monochrome: true,
  brand: "#E4E4E7",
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
