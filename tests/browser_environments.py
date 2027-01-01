"""离线浏览器回归。安装 playwright、jinja2 和 Chromium 后独立执行本脚本。

用真实管理模板和 CSS，所有请求由 Playwright 拦截。主动延迟旧请求，
直到新弹窗已渲染才返回，避免靠 sleep 猜测响应顺序。
"""
import argparse
import asyncio
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader
from playwright.async_api import expect, async_playwright


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = Environment(loader=FileSystemLoader(ROOT / 'templates'), autoescape=True)
ORIGIN = 'https://admin.invalid'
ENVS = [dict(id=i, name=f'环境{i}', uid=f'env-{i}', enabled=True) for i in (1, 2)]
APPS = [dict(id=i, name=f'App{i}', display_name=f'应用{i}', uid=f'app-{i}',
             category='Test', enabled=True) for i in (1, 2)]
TOKENS = [dict(id=i, name=f'测试{i}', uid=f'token-{i}', token='', enabled=True,
               environment_id=i, environment_uid=f'env-{i}', environment_name=f'环境{i}')
          for i in (1, 2)]


async def check_memory(page, pending):
    await page.goto(ORIGIN + '/admin/environments')
    await expect(page.locator('#envList tr')).to_have_count(2)
    box = page.locator('#memoryList')
    clear = page.locator('#clearMemoriesBtn')
    close = page.get_by_role('button', name='关闭')
    await page.evaluate('() => { window.oldRequest = showMemories(1) }')
    old = await pending.get()
    await expect(clear).to_be_disabled()
    await close.click()
    await page.get_by_role('button', name='查看/删除记忆').last.click()
    current = await pending.get()
    assert '/environments/2/memories' in current.request.url
    await current.fulfill(json=[{'id': 2, 'output': '新记忆'}])
    await expect(box).to_contain_text('新记忆')
    await old.fulfill(json=[{'id': 1, 'output': '旧记忆'}])
    await page.evaluate('window.oldRequest')
    await expect(page.locator('#memoryEnvName')).to_have_text('环境2')
    await expect(box).to_contain_text('新记忆')
    await expect(box).not_to_contain_text('旧记忆')
    await expect(clear).to_be_enabled()
    # 同一环境连续刷新时，仅核对环境 ID 还不够。
    await page.evaluate('() => { window.olderReload = reloadMemories() }')
    older = await pending.get()
    await page.evaluate('() => { window.newerReload = reloadMemories() }')
    newer = await pending.get()
    await newer.fulfill(json=[])
    await page.evaluate('window.newerReload')
    await older.fulfill(status=503, json={'error': '暂时不可用'})
    await page.evaluate('window.olderReload')
    await expect(box).to_contain_text('暂无记忆')
    await expect(clear).to_be_enabled()
    print('通过  记忆列表乱序返回')

    # 分开检验 HTTP 状态和响应结构，错误时不能恢复清空按钮。
    for status, body in [(404, []), (200, {'error': '格式错误'}), (200, [None])]:
        await close.click()
        await page.get_by_role('button', name='查看/删除记忆').first.click()
        route = await pending.get()
        await route.fulfill(status=status, json=body)
        await expect(box.get_by_role('alert')).to_contain_text('加载失败')
        await expect(box).not_to_contain_text('新记忆')
        await expect(clear).to_be_disabled()
    print('通过  记忆加载错误保持禁用')


async def check_permissions(page, pending):
    await page.goto(ORIGIN + '/admin/tokens')
    await expect(page.locator('#tokensList tr')).to_have_count(2)
    save = page.locator('#permissionSaveBtn')
    await page.evaluate("() => { window.oldRequest = showPermissions(1, 'token-1') }")
    old = await pending.get()
    await expect(save).to_be_disabled()
    await page.locator('#tokensList').get_by_role('button', name='查看').last.click()
    current = await pending.get()
    assert current.request.url.endswith('/tokens/2/apps')
    await current.fulfill(json=[APPS[1]], headers={'X-Token-Uid': 'token-2'})
    await expect(save).to_be_enabled()
    await old.fulfill(json=[APPS[0]], headers={'X-Token-Uid': 'token-1'})
    await page.evaluate('window.oldRequest')
    await expect(page.locator('#editTokenName')).to_have_value('测试2')
    await expect(page.locator('#editEnvSelect')).to_have_value('2')
    await expect(page.locator('#editAppPermissions input:checked')).to_have_value('2')
    await save.click()
    update = await pending.get()
    assert update.request.method == 'PUT' and update.request.url.endswith('/tokens/2/apps')
    payload = update.request.post_data_json
    assert payload['app_ids'] == [2] and payload['app_uids']['2'] == 'app-2'
    assert payload['token_uid'] == 'token-2'
    assert payload['original_app_uids'] == {'2': 'app-2'}
    assert payload['original_environment_uid'] == 'env-2'
    assert payload['environment_id'] == 2 and payload['environment_uid'] == 'env-2'
    print('通过  权限弹窗乱序返回与提交对象身份')

    modal = page.locator('#permissionModal')
    await modal.get_by_role('button', name='取消', exact=True).click()
    # 下一次加载环境列表失败时仍可编辑应用，但提交须省略环境字段。
    await page.route(ORIGIN + '/admin/api/environments',
                     lambda route: route.fulfill(status=503, json={}), times=1)
    await page.locator('#tokensList').get_by_role('button', name='查看').first.click()
    latest = await pending.get()
    await latest.fulfill(json=[APPS[0]], headers={'X-Token-Uid': 'token-1'})
    await expect(save).to_be_enabled()
    # 旧 PUT 完成后会刷新列表，此时新弹窗应仍可操作。
    async with page.expect_request(ORIGIN + '/admin/api/tokens'):
        await update.fulfill(json={'success': True})
    await expect(modal).to_be_visible()
    await expect(page.locator('#editTokenName')).to_have_value('测试1')
    await expect(page.locator('#editEnvSelect')).to_be_disabled()
    await expect(save).to_be_enabled()
    print('通过  旧保存响应不关闭新弹窗')

    await save.click()
    rejected = await pending.get()
    assert rejected.request.url.endswith('/tokens/1/apps')
    assert 'environment_id' not in rejected.request.post_data_json
    async with page.expect_event('dialog') as prompt:
        await rejected.fulfill(status=409, json={'error': '对象已变更'})
    dialog = await prompt.value
    await dialog.dismiss()
    assert '对象已变更' in dialog.message
    await expect(save).to_be_disabled()
    await modal.get_by_role('button', name='取消', exact=True).click()
    # 权限响应与 Token/应用列表跨越了同 ID 重建，不能展示拼接出的旧表单。
    for uid, app in [('recreated', APPS[0]), ('token-1', dict(APPS[0], uid='recreated'))]:
        await page.locator('#tokensList').get_by_role('button', name='查看').first.click()
        stale = await pending.get()
        async with page.expect_event('dialog') as prompt:
            await stale.fulfill(json=[app], headers={'X-Token-Uid': uid})
        dialog = await prompt.value
        await dialog.dismiss()
        assert '刷新' in dialog.message
        await expect(modal).to_be_hidden()
        await expect(save).to_be_disabled()
    print('通过  加载及保存阶段拦截过期表单')


async def main(channel):
    pending = asyncio.Queue()
    errors = []

    async def handle(route):
        req = route.request
        path = urlsplit(req.url).path
        if req.url in (ORIGIN + '/admin/environments', ORIGIN + '/admin/tokens'):
            html = TEMPLATES.get_template(path.split('/')[-1] + '.html').render()
            await route.fulfill(content_type='text/html; charset=utf-8', body=html)
        elif path == '/static/css/main.css':
            await route.fulfill(path=ROOT / 'static/css/main.css')
        elif path.startswith('/admin/api/tokens/') or path.endswith('/memories'):
            pending.put_nowait(route)
        elif path in data:
            await route.fulfill(json=data[path])
        else:
            await route.abort()

    data = {'/admin/api/environments/examples': [], '/admin/api/environments': ENVS,
            '/admin/api/apps': APPS, '/admin/api/tokens': TOKENS}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel=channel)
        try:
            page = await browser.new_page(service_workers='block')
            page.on('pageerror', errors.append)
            await page.route('**/*', handle)
            await asyncio.wait_for(check_memory(page, pending), 15)
            await asyncio.wait_for(check_permissions(page, pending), 15)
            assert not errors and pending.empty(), errors
        finally:
            await browser.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--channel', help='可选，例如 chrome 使用本机 Chrome 和临时配置目录')
    asyncio.run(main(parser.parse_args().channel))
