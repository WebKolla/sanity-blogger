<div align="center">

<a href="https://github.com/WebKolla/sanity-blogger"><img src="docs/banner.png" alt="Sanity Blogger: Claude researches, writes and SEO-checks blog posts, then publishes them to Sanity after you approve" width="100%"></a>

<h3>Your blog, written while you sleep. Published only when you say so.</h3>

**An open-source AI blog writer for [Sanity](https://www.sanity.io).** Claude researches, writes and SEO-checks
articles for your site, then publishes them to Sanity once you approve them. It runs on a schedule in your own
AWS account, with your own keys.

[![CI](https://github.com/WebKolla/sanity-blogger/actions/workflows/ci.yml/badge.svg)](https://github.com/WebKolla/sanity-blogger/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/python-3.13-3776ab.svg?logo=python&logoColor=white)](https://www.python.org)
[![AWS SAM](https://img.shields.io/badge/deploy-AWS%20SAM-ff9900.svg?logo=amazonaws&logoColor=white)](template.yaml)
[![Claude](https://img.shields.io/badge/LLM-Claude-d97757.svg)](https://www.anthropic.com/claude)
[![Sanity](https://img.shields.io/badge/CMS-Sanity-f03e2f.svg?logo=sanity&logoColor=white)](https://www.sanity.io)
[![Tests](https://img.shields.io/badge/tests-122%20offline-5BD69A.svg)](#development)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-E07A5F.svg)](CONTRIBUTING.md)
[![GitHub stars](https://img.shields.io/github/stars/WebKolla/sanity-blogger?style=social)](https://github.com/WebKolla/sanity-blogger/stargazers)

[**Quick start**](#quick-start) · [**How it works**](#how-it-works) · [**Configuration**](#configuration) · [**Costs**](#costs) · [**Roadmap**](#roadmap) · [**FAQ**](#faq)

</div>

<br>

<p align="center">
  <img src="docs/demo.svg" alt="Animated terminal: deploy with sam, then a dry run that researches, writes, revises after a failed check and ends with an APPROVED article scoring 0.92" width="100%">
  <br><sub>Illustrative dry run. Log lines are shortened; your titles, scores and timings will differ.</sub>
</p>

```mermaid
flowchart LR
    S([Schedule or manual run]) --> T[Topic discovery]
    T --> R[Research brief]
    R --> W[Writer]
    W --> I[Images]
    I --> C{Quality check}
    C -- needs work --> V[Revise from feedback] --> C
    C -- rejected --> X([Nothing sent])
    C -- passed --> E[Review email] --> A{You approve?}
    A -- yes --> P[(Sanity)]
    A -- no --> D([Declined])
```

## Why Sanity Blogger?

Most AI blog tools are hosted SaaS products. They write straight into your CMS and charge per seat. Sanity
Blogger is a small, auditable serverless app that you deploy yourself:

- **Bring your own everything.** Your site description, topics, internal links, tone and Sanity schema go in
  one JSON file. Your credentials go in one Secrets Manager secret. Nothing is shared with a third-party service
  beyond the APIs you choose.
- **Quality gate before you see it.** A deterministic checker scores every draft for fact coverage, on-page
  SEO, must-include coverage, uniqueness against your published posts, and readability. Failed checks become
  concrete instructions that are fed back to the writer for an automatic revision.
- **A human stays in charge.** The email links to a review page that shows the full article. Nothing is
  published until you click **Approve** (an HTTP POST). Email link scanners therefore can't publish by accident,
  and a double click can't publish twice. Prefer full automation? Switch to `auto` or `draft` mode.
- **Works with any Sanity schema.** Map title, slug, body, images, author, categories and SEO fields to your
  own field paths, including nested objects. Publish live or as drafts. The body is proper
  [Portable Text](https://www.portabletext.org), so it renders in any Sanity frontend (Next.js, Astro, Remix,
  Nuxt, SvelteKit…).
- **Structured output end to end.** Claude returns schema-validated JSON with a Markdown body, and the code
  converts the Markdown to Portable Text deterministically. This needs far fewer tokens than asking the model to
  write Portable Text, and the output can't come back as malformed JSON.
- **Cheap to run.** DynamoDB is on-demand with TTL cleanup, there is no idle compute, Lambda runs on arm64, and
  metrics are batched into one CloudWatch call per run. Claude costs are logged and charted for each run.
- **Tested.** 120+ offline unit tests (no AWS account or API key needed) and CI on every push.

### Who is it for?

| You are… | Use it to… |
|---|---|
| **A founder or small team on Sanity** | Keep a steady publishing cadence for SEO without hiring a content team or handing your CMS to a SaaS. |
| **An agency running client sites** | Deploy one stack per client, each with its own topics, voice and schema mapping, and approve posts from your inbox. |
| **A developer who wants an auditable pipeline** | Read every prompt, check and IAM permission. It's about 2,600 lines of plain Python, not a black box. |

## Contents

- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Sanity schema mapping](#sanity-schema-mapping)
- [Approval modes](#approval-modes)
- [Quality checks](#quality-checks)
- [Running locally](#running-locally)
- [Operations](#operations)
- [Costs](#costs)
- [Security](#security)
- [Development](#development)
- [Roadmap](#roadmap)
- [FAQ](#faq)
- [Credits and acknowledgements](#credits-and-acknowledgements)

## How it works

| Step | What happens | Claude call? |
|---|---|---|
| **Topic discovery** | Picks the next unpublished topic from `site.json`, favouring the least-covered category. When the list runs out, Claude proposes a new topic that doesn't repeat anything already published or pending. | Only when generating |
| **Research** | Builds a brief: search intent, primary and secondary keywords, key facts, practical points, outline, must-include items and FAQs. | Yes (effort `medium`) |
| **Writer** | Writes the article as Markdown, plus title, slug, meta title and description, excerpt, keywords and image search terms. | Yes (effort `high`) |
| **Images** | Searches your Cloudinary library first, then Pexels. Both are optional. | No |
| **Content checker** | Scores the draft from 0 to 100 (see [Quality checks](#quality-checks)). If it isn't approved, the writer revises it from the checker's feedback, up to `MaxRevisions` times. | No |
| **Delivery** | Emails you a review link, publishes straight away, or creates a Sanity draft (see [Approval modes](#approval-modes)). | No |

Workflow state, the article, its quality report and per-step timings are stored in DynamoDB. Unpublished
workflows expire automatically after 30 days. Published records are kept so that new articles can be checked
against them for uniqueness.

## Quick start

### Prerequisites

- An AWS account and the [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html).
- Access to Claude in Amazon Bedrock for the model you want (default `anthropic.claude-opus-5-5`) in your
  region. Check the [model access page](https://console.aws.amazon.com/bedrock/home#/modelaccess). To use an
  Anthropic API key instead, set `LlmProvider=anthropic`.
- A Sanity project and an API token with **Editor** permissions (Sanity → Manage → API → Tokens).
- Optional: a [Pexels API key](https://www.pexels.com/api/) and/or Cloudinary credentials for images.
- For email approval: an [SES-verified](https://docs.aws.amazon.com/ses/latest/dg/creating-identities.html)
  sender address. In the SES sandbox, recipients must be verified too.

### 1. Describe your site

```bash
git clone https://github.com/WebKolla/sanity-blogger.git
cd sanity-blogger
cp src/site.example.json src/site.json
```

Edit `src/site.json` and fill in at least `site.name`, `site.url`, `site.description`, a few `topics`, your
`internal_links` and `sanity.project_id` / `sanity.dataset`. All the options are described in
[Configuration](#configuration).

### 2. Store your credentials

```bash
aws secretsmanager create-secret \
  --name sanity-blogger/credentials \
  --secret-string '{
    "sanity_token": "sk...",
    "pexels_api_key": "optional",
    "cloudinary_cloud_name": "optional",
    "cloudinary_api_key": "optional",
    "cloudinary_api_secret": "optional",
    "anthropic_api_key": "only if LlmProvider=anthropic"
  }'
```

Leave out any keys you don't use.

### 3. Deploy

```bash
sam build
sam deploy --guided   # answers are saved to samconfig.toml for next time
```

The guided deploy asks for the [stack parameters](#stack-parameters). At minimum, set `SenderEmail`
(and optionally `RecipientEmails`) so review emails can be sent.

### 4. Generate your first article

```bash
aws lambda invoke --function-name <WorkflowFunctionName output> \
  --cli-binary-format raw-in-base64-out \
  --payload '{"topic": "How to Dial In Espresso at Home"}' out.json && cat out.json
```

`topic` is optional. Without it, the next topic is chosen for you. After that, the schedule takes over.

## Configuration

### Stack parameters

| Parameter | Default | Description |
|---|---|---|
| `LlmProvider` | `bedrock` | `bedrock` (Claude in Amazon Bedrock, IAM auth) or `anthropic` (Claude API key from the secret). |
| `ModelId` | provider default | `anthropic.claude-opus-5-5` on Bedrock or `claude-opus-5-5` on the Claude API. Any current Claude model works, e.g. `anthropic.claude-sonnet-5-5` for lower cost. |
| `FallbackModelId` | — | Model to retry with if the primary model declines a request. |
| `CredentialsSecretName` | `sanity-blogger/credentials` | Secret created in step 2. |
| `ApprovalMode` | `email` | `email`, `auto` or `draft`. See [Approval modes](#approval-modes). |
| `SenderEmail` / `RecipientEmails` | — | Review email addresses. Recipients default to the sender. |
| `ScheduleExpression` | `cron(0 9 ? * MON-FRI *)` | Any [EventBridge Scheduler expression](https://docs.aws.amazon.com/scheduler/latest/UserGuide/schedule-types.html). |
| `ScheduleTimezone` | `UTC` | IANA zone, e.g. `Europe/London` (DST-aware). |
| `ScheduleState` | `ENABLED` | Set `DISABLED` to run on demand only. |
| `MaxRevisions` | `1` | How many automatic rewrite rounds the writer gets after a failed check. |
| `ReservedConcurrency` | `1` | Guarantees one run at a time. Set `0` if your account's Lambda concurrency limit is too low to reserve. |

### `site.json`

Anything you leave out falls back to a default (see `src/sanity_blogger/config.py`).

| Key | Purpose |
|---|---|
| `site.name`, `site.url`, `site.description` | **Required.** Tell the agents who you are and what you write about. |
| `site.audience`, `site.voice`, `site.language` | Who you're writing for, the tone, and the locale (spelling, units). |
| `site.brand_guidance` | When and how often to mention your brand. |
| `site.post_url_template` | How published URLs are built, e.g. `{site_url}/blog/{slug}`. |
| `content.word_count` | Target length range. The checker enforces it. |
| `content.must_include` | Items every article must cover (added to the research brief's own list). |
| `content.extra_instructions` | Anything else the writer should always do. |
| `content.image_count`, `content.image_query_suffix` | Number of images and a suffix added to stock searches (e.g. your niche). |
| `internal_links` | `[{anchor, url}]`. The writer links to 2–6 of these where they help the reader. |
| `topics` | `[{title, category, keywords}]`. Your editorial backlog. |
| `generate_topics_when_exhausted` | Let Claude propose new topics once the backlog is used up. |
| `quality.*` | Thresholds and weights. See [Quality checks](#quality-checks). |
| `images.providers` | Order of image sources: `["cloudinary", "pexels"]`. |
| `images.cloudinary_folder` / `cloudinary_tag` | Limit Cloudinary searches to a folder or tag. |
| `sanity.*` | Project, dataset and schema mapping. See below. |

`SANITY_PROJECT_ID` and `SANITY_DATASET` environment variables override the values in the file.

## Sanity schema mapping

By default, documents are created in the shape used by Sanity's standard blog template:

```jsonc
{
  "_type": "post",
  "title": "...", "slug": {"current": "..."}, "excerpt": "...",
  "mainImage": {"asset": {...}, "alt": "..."},
  "body": [/* Portable Text: h2/h3, lists, links, bold/italic, inline images */],
  "author": {"_ref": "author-..."}, "categories": [{"_ref": "category-..."}],
  "publishedAt": "2026-01-01T09:00:00Z"
}
```

Adjust `sanity.fields` to fit your schema. Values are field paths, dotted paths create nested objects, and
`null` leaves a field out. For example, a schema that keeps SEO fields in a `metadata` object, uses an
`authors` array and stores a date-only publish date:

```json
"sanity": {
  "document_type": "blog.post",
  "fields": {
    "title": null,
    "slug": "metadata.slug",
    "seo_title": "metadata.title",
    "seo_description": "metadata.description",
    "main_image": "metadata.image",
    "body": "body",
    "author": "authors",
    "categories": "categories",
    "published_at": "publishDate",
    "excerpt": null
  },
  "author_multiple": true,
  "published_at_format": "date",
  "extra_fields": { "metadata._type": "metadata", "featured": false },
  "author": { "type": "person", "name": "Editorial Team", "slug": "editorial-team" },
  "category_type": "blog.category"
}
```

Other notes on publishing:

- **Authors and categories.** Existing documents are matched by slug. Missing ones are created.
- **Images.** Images are uploaded to Sanity's CDN in parallel. The first becomes the main image, and the rest
  are placed before every second H2. Use `image_alt_field` and `image_caption_field` to name the fields on
  your image objects. If you use Pexels photos, set `image_caption_field` to a field your frontend displays.
  Each image then carries its photographer credit ("Photo by … on Pexels"), as the
  [Pexels guidelines](https://www.pexels.com/api/documentation/#guidelines) ask.
- **Idempotency.** The document ID is derived from the workflow ID, so a retry or a second click replaces the
  same document instead of creating a duplicate.
- **Drafts.** Set `publish_as_draft: true`, or use `ApprovalMode=draft`, to create `drafts.*` documents that
  you publish from Sanity Studio.

## Approval modes

| Mode | APPROVED article | NEEDS_REVISION article | REJECTED article |
|---|---|---|---|
| `email` (default) | Review email | Review email | Nothing sent |
| `auto` | Published immediately | Review email | Nothing sent |
| `draft` | Sanity draft | Sanity draft | Nothing sent |

The review link stays valid for 7 days (`APPROVAL_TTL_DAYS`). Only a SHA-256 hash of the token is stored, and
the token is single-use. You can also approve from your terminal:
`python -m sanity_blogger.cli publish <workflow_id>`.

## Quality checks

The checker is plain Python. It makes no model calls and costs nothing to run. Each check scores 0–1 with
partial credit:

| Check | Default weight | What it measures |
|---|---|---|
| Fact coverage | 25% | Share of the research brief's key facts that appear in the article |
| SEO | 20% | Keyword in title, intro and meta description; keyword density; meta title and description lengths; internal links; images |
| Research alignment | 20% | Coverage of must-include items. A failure is critical. |
| Uniqueness | 20% | Overlap of 3-word shingles and title similarity with your last 20 published articles. A near-duplicate is rejected. |
| Readability | 15% | Flesch reading ease, word count range and overused words |

A score of `approve_threshold` (0.85) or higher with no critical failure is **APPROVED**. A score of
`reject_threshold` (0.70) or higher is **NEEDS_REVISION**. Anything lower is **REJECTED**. Every failed
sub-check produces a concrete instruction, such as "Make meta_description 120–160 characters (currently 98)".
These instructions go to the writer for revision and appear in the review email.

## Running locally

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env    # then edit; values can come from env vars instead of Secrets Manager
set -a; . ./.env; set +a
cd src
python -m sanity_blogger.cli check-config
python -m sanity_blogger.cli run --dry-run        # writes and checks an article, publishes nothing
python -m sanity_blogger.cli run --topic "..."    # full run, using the deployed table
python -m sanity_blogger.cli show <workflow_id>
python -m sanity_blogger.cli publish <workflow_id> [--draft]
```

A dry run still needs AWS credentials, because workflow state goes to the DynamoDB table named by `TABLE_NAME`.

## Operations

- **Logs.** Logs are JSON lines in CloudWatch, one log group per function. In Logs Insights, filter with
  `filter workflow_id = "wf-..."`.
- **Dashboard.** The `DashboardUrl` stack output shows runs, approval outcomes, quality score, estimated Claude
  cost and step durations.
- **State.** `python -m sanity_blogger.cli show <id>` prints a workflow. Status values are: `discovering_topic`,
  `researching`, `writing`, `sourcing_images`, `checking`, `revising`, then `rejected`, `awaiting_approval`,
  `publishing`, `published`, `drafted`, `declined` or `failed`.
- **No duplicate runs.** Lambda async retries and scheduler retries are disabled, and reserved concurrency is 1,
  so a timeout can't produce two articles. The writer also skips revision rounds when the invocation is running
  out of time.
- **Slow approvals.** If publishing takes longer than API Gateway's 30-second limit, your browser shows a
  gateway timeout, but the function keeps running and finishes the publish. Reload the review page to see the
  final status. If an attempt is cut off, the Approve button comes back after 3 minutes. Retrying is safe because
  publishing is idempotent.

## Costs

Claude usage dominates the cost. Each run stores its token counts and an estimated cost (from Anthropic list
prices) in DynamoDB and on the dashboard. A typical article takes one research call and one writing call,
plus a revision when the first draft doesn't pass. Bedrock pricing can differ from list prices, so check your
AWS bill for actual numbers. To cut costs, choose a smaller model with `ModelId`, set `MaxRevisions=0`, or
shorten `content.word_count`. DynamoDB, Lambda, SES, API Gateway and CloudWatch typically cost cents per month
at one article a day.

## Security

- No credentials are stored in code or environment variables. They are read from one Secrets Manager secret,
  and the IAM policy grants access to that secret only.
- IAM is least-privilege. Claude access is `bedrock-mantle:CreateInference`. DynamoDB access covers only the
  workflow table. CloudWatch writes are limited to the `SanityBlogger` namespace. SES can only send.
- Review tokens are 256-bit random values. Only their SHA-256 hash is stored, they are compared in constant
  time, they expire, and they are single-use.
- Everything rendered from model output (review page, email) is HTML-escaped. Only `http(s)`, relative and
  `mailto` links are rendered.
- The review endpoint is throttled and sends `noindex` and `no-referrer` headers.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Development

```bash
pip install -r requirements-dev.txt
make test     # pytest with moto; no AWS account or API key needed
make lint     # ruff + cfn-lint
```

```
src/
  site.example.json        # copy to site.json
  sanity_blogger/
    handlers.py            # Lambda entry points (workflow + review/approval)
    pipeline.py            # orchestration, revision loop, delivery
    agents/                # topics, research, writer, checker
    llm.py                 # Claude via Bedrock or the Claude API, structured output
    sanity.py              # schema-mapped, idempotent publishing
    portable_text.py       # Markdown -> Portable Text (+ HTML preview)
    images.py, store.py, notify.py, metrics.py, credentials.py, config.py, cli.py
template.yaml              # AWS SAM: table, functions, schedule, API, dashboard
tests/
```

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) and the
[code of conduct](CODE_OF_CONDUCT.md). Ideas that would make good first contributions (also on the [Roadmap](#roadmap)):

- Keyword-volume providers (e.g. Google Ads Keyword Planner or DataForSEO) behind the research step
- Approval through Slack or Microsoft Teams as well as email
- More image providers (Unsplash, your own S3 bucket)
- A one-click "Deploy to AWS" button using the AWS Serverless Application Repository

## Roadmap

These are ideas, not promises. 👍 the matching issue, or open one, to vote.

- [ ] One-click **Deploy to AWS** through the AWS Serverless Application Repository
- [ ] Approve from **Slack or Microsoft Teams** as well as email
- [ ] Keyword-volume providers (Google Ads Keyword Planner, DataForSEO) behind the research step
- [ ] More image sources (Unsplash, your own S3 bucket)
- [ ] Refresh mode: update and re-check older posts instead of only writing new ones
- [ ] Other headless CMSs behind the same pipeline (Contentful, Strapi, Payload)

## FAQ

**Does it work with my frontend?** Yes. Sanity Blogger only writes documents to Sanity. Whatever already renders
your Sanity posts (Next.js, Astro, Gatsby, Remix, Nuxt and so on) will render these too.

**Do I need AWS?** Yes. It deploys as an AWS SAM stack (Lambda, DynamoDB, API Gateway, SES, EventBridge
Scheduler). Claude can be reached through Amazon Bedrock or the Claude API.

**Can it write in other languages?** Yes. Set `site.language` (for example `de-DE`), and write your topics
and must-include items in that language. The quality checks are Unicode-aware.

**Can it use a different LLM?** It is built around Claude: structured outputs, adaptive thinking and effort
levels. Any current Claude model works, from Haiku for low cost to Opus for top quality.

**Will it publish without me?** Only if you choose `ApprovalMode=auto`, and then only for articles that pass
every quality check. The default is to email you for approval.

## Credits and acknowledgements

Sanity Blogger was created by **[Chin Perera](https://github.com/WebKolla)**. It is maintained with help from
[contributors](https://github.com/WebKolla/sanity-blogger/graphs/contributors).

It stands on the shoulders of:

- **[Claude](https://www.anthropic.com/claude)** by Anthropic, the model that researches and writes. It is
  called through the official [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python), either
  directly or through [Claude in Amazon Bedrock](https://aws.amazon.com/bedrock/claude/). Much of this codebase
  was written with [Claude Code](https://claude.com/claude-code).
- **[Sanity](https://www.sanity.io)**, the content platform, and the
  [Portable Text](https://www.portabletext.org) specification.
- **[Amazon Web Services](https://aws.amazon.com)**: Lambda, DynamoDB, API Gateway, SES, EventBridge
  Scheduler, Secrets Manager, CloudWatch, and [AWS SAM](https://aws.amazon.com/serverless/sam/) for
  deployment.
- **[Pexels](https://www.pexels.com)** for free stock photography through the
  [Pexels API](https://www.pexels.com/api/), and **[Cloudinary](https://cloudinary.com)** for media management.
  Thank you to the photographers who share their work there.
- **Rudolf Flesch**, whose [reading-ease formula](https://en.wikipedia.org/wiki/Flesch%E2%80%93Kincaid_readability_tests)
  (1948) powers the readability check.
- Open-source tools: [boto3](https://github.com/boto/boto3), [Requests](https://requests.readthedocs.io),
  [moto](https://github.com/getmoto/moto), [pytest](https://pytest.org), [Ruff](https://github.com/astral-sh/ruff),
  [cfn-lint](https://github.com/aws-cloudformation/cfn-lint) and [uv](https://github.com/astral-sh/uv).

If you use Sanity Blogger in research or writing, see [CITATION.cff](CITATION.cff).

### Contributors

<a href="https://github.com/WebKolla/sanity-blogger/graphs/contributors"><img src="https://contrib.rocks/image?repo=WebKolla/sanity-blogger" alt="Contributors"></a>

### Star history

If Sanity Blogger is useful to you, a ⭐ on GitHub helps other people find it.

<a href="https://star-history.com/#WebKolla/sanity-blogger&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=WebKolla/sanity-blogger&type=Date&theme=dark">
    <img alt="Star history chart" src="https://api.star-history.com/svg?repos=WebKolla/sanity-blogger&type=Date" width="600">
  </picture>
</a>

### Trademarks

Sanity Blogger is an independent open-source project. It is not affiliated with, endorsed by, or sponsored by
Sanity AS, Anthropic PBC, Amazon Web Services, Pexels or Cloudinary. "Sanity", "Claude", "AWS" and the other
product names are trademarks of their respective owners and are used here only to describe what this software
works with.

## License

[MIT](LICENSE) © Chin Perera and Sanity Blogger contributors
