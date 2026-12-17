"""Validate the rendered SDK site and examples against a clean wheel installation."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urljoin, urlsplit

from scripts.build.packages import ROOT, VERSION
from scripts.check.distribution import artifacts, install, typecheck, verify

SITE = ROOT / 'site'
DOCS = ROOT / 'docs/sdk'
PUBLIC = 'https://zmjlucas.github.io/lite3-studio/'
GITHUB = 'https://github.com/zmjlucas/lite3-studio/'


class Page(HTMLParser):
    def __init__(self, path: Path):
        super().__init__()
        self.anchors = set()
        self.links = set()
        self.snippets = []
        self.in_pre = False
        html = path.read_text(encoding='utf-8')
        if not html.strip():
            raise ValueError(f'Empty page or unresolved example in {path}')
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == 'pre':
            self.in_pre = True
            self.snippets.append('')
        for key, value in attrs:
            if key == 'id':
                self.anchors.add(value)
            if key in ('href', 'src') and value:
                self.links.add(value)

    def handle_endtag(self, tag):
        if tag == 'pre':
            self.in_pre = False

    def handle_data(self, data):
        if self.in_pre:
            self.snippets[-1] += data


def verify_site() -> None:
    if not json.loads((SITE / 'search.json').read_text(encoding='utf-8'))['items']:
        raise ValueError('The search index contains no SDK pages.')
    pages = {path: Page(path) for path in SITE.rglob('*.html') if path.name != '404.html'}
    errors = []
    rendered = {code.strip() for page in pages.values() for code in page.snippets}
    for example in (DOCS / 'examples').glob('*.py'):
        if example.read_text(encoding='utf-8').strip() not in rendered:
            errors.append(f'Missing or altered example {example.name}')
    for source in DOCS.rglob('*.md'):
        relative = source.relative_to(DOCS)
        path = SITE / (relative if source.name == 'index.md' else relative.with_suffix('') / 'index.md')
        if path.with_suffix('.html') not in pages:
            errors.append(f'No rendered page for {relative}')
    for path, page in pages.items():
        url = PUBLIC + path.relative_to(SITE).as_posix().removesuffix('index.html')
        for link in page.links:
            absolute = urljoin(url, link)
            parts = urlsplit(absolute)
            if absolute.startswith(GITHUB):
                match = re.match(r'/zmjlucas/lite3-studio/(?:blob|tree)/(?:dev|main)/(.+)', parts.path)
                if match and not (ROOT / unquote(match[1])).exists():
                    errors.append(f'Broken repository link from {path} to {link}')
            if not absolute.startswith(PUBLIC):
                continue
            destination = SITE / unquote(parts.path.removeprefix('/lite3-studio/'))
            if destination.is_dir():
                destination /= 'index.html'
            fragment = unquote(parts.fragment)
            if not destination.is_file() or (fragment and destination in pages and fragment not in pages[destination].anchors):
                errors.append(f'{path.relative_to(SITE)} links to missing {link}')
    if errors:
        raise ValueError('\n'.join(sorted(set(errors))))
    print(f'Verified links, anchors and assets for {len(pages)} SDK pages.')


if __name__ == '__main__':
    wheel, _, archive = artifacts()
    verify(wheel, archive)
    readme = (ROOT / 'README.md').read_text(encoding='utf-8')
    if GITHUB + f'releases/download/v{VERSION}/{wheel.name}' not in readme:
        raise ValueError('Update the SDK install URL in README.md for this release.')
    examples = sorted((DOCS / 'examples').glob('*.py'))
    if not examples:
        raise ValueError('No SDK examples found.')
    with TemporaryDirectory(prefix='lite3 SDK docs ') as workspace:
        temp = Path(workspace)
        typecheck(temp, install(temp, wheel), examples)
    subprocess.run([sys.executable, '-m', 'zensical', 'build', '--clean', '--strict'], cwd=ROOT, check=True)
    verify_site()
