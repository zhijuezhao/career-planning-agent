"""BOSS 页面取证脚本（S4.2）：只从 DOM 读"岗位事实"，不读任何 HR 个人信息。

与上游的关系：
    页面结构（class 名、字段位置）参考 BossHunter 的采集实现与真机实测确认，
    但这些脚本是按**我们自己的字段集**重写的，没有复制上游源码
    （上游是 PolyForm Noncommercial 许可，不适合直接把代码搬进本仓库）。

两个刻意的差异：
    1. **返回对象而不是 JSON 字符串**。`Runtime.evaluate` 带 `returnByValue`，
       直接把对象传回来更省一次解析，也少一类"字符串里再套 JSON"的故障。
    2. **不读 HR 姓名 / 职位 / 活跃状态**。上游会读，我们不需要；数据边界放在取证这一层，
       比"读出来再过滤"更可靠——库里根本没有这些字段的来源。
"""

from __future__ import annotations

import re
from urllib.parse import quote, urlencode

BOSS_HOST = "https://www.zhipin.com"
SEARCH_PATH = "/web/geek/job"
#: 列表页滚动加载的容器（新老两套页面结构都兼容）。
LIST_CONTAINER_SELECTOR = ".job-list-container, .rec-job-list, .job-list-box"

#: 搜索页地址。`city_code` 用 BOSS 自己的城市编号（见 cities.py），`query` 需要 URL 编码。
SEARCH_URL = BOSS_HOST + SEARCH_PATH + "?query={keyword}&city={city_code}"


def search_url(keyword: str, city_code: str, *, page: int | None = None) -> str:
    """拼搜索地址。`page` 只对"翻页型"页面有用；滚动型页面靠 `JS_DISPATCH_LIST_SCROLL`。"""
    url = SEARCH_URL.format(keyword=quote(keyword), city_code=city_code)
    return f"{url}&page={page}" if page and page > 1 else url


def filter_query(filters: dict[str, list[str]] | None) -> str:
    """把筛选条件拼成查询串（`&` 开头，无筛选时返回空串），供未来扩展用。"""
    if not filters:
        return ""
    params: dict[str, str] = {}
    for key, values in filters.items():
        cleaned = [str(v).strip() for v in (values or []) if str(v).strip()]
        if cleaned:
            params[key] = ",".join(cleaned)
    return ("&" + urlencode(params)) if params else ""


#: 页面地址（判断"是否被跳到登录页"要用）。
JS_PAGE_URL = "location.href"


def job_id_from_url(url: str) -> str:
    """从详情页地址里取 BOSS 的岗位 id：`/job_detail/abc123.html?...` → `abc123`。

    取不到就退回整条地址（保证 `boss_id` 非空，去重仍可用）。
    """
    path = str(url or "").split("?")[0].split("#")[0].rstrip("/")
    name = path.rsplit("/", 1)[-1]
    if name.endswith(".html"):
        name = name[: -len(".html")]
    return name or path or str(url or "").strip()


#: 详情页路径（允许百分号编码，但不允许再带子路径）。
_DETAIL_PATH = re.compile(r"^/job_detail/([^/?#]+?)(?:\.html)?/?$")


def public_job_url(url_or_path: str) -> str | None:
    """把采集到的详情页地址规范成**可对外展示的公开链接**。

    为什么必须规范化：BOSS 列表里的 href 常常带 `?lid=...&securityId=...` 这类
    会话/风控参数，它们会过期，也可能和登录态绑定——直接展示给用户，点开就是 404
    或者别人的会话。这里只保留"主机 + /job_detail/<id>.html"，与登录态无关。

    非详情页地址（搜索页、公司页、空值）返回 None，调用方据此跳过这一行。
    """
    raw = str(url_or_path or "").strip()
    if not raw:
        return None
    # 去掉查询串与锚点，再去掉协议/主机的干扰。
    path = raw.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    if path.startswith(BOSS_HOST):
        path = path[len(BOSS_HOST):]
    if path.startswith("./"):
        path = path[2:]
    if not path.startswith("/"):
        path = "/" + path
    matched = _DETAIL_PATH.match(path)
    if not matched:
        return None
    job_id = matched.group(1).removesuffix(".html")
    if not job_id:
        return None
    return f"{BOSS_HOST}/job_detail/{job_id}.html"

#: 搜索页是否已经渲染出岗位卡片（用于"开了页但没内容"的早期判定）。
JS_SEARCH_READY = """
(() => {
    // 搜索页是否已渲染出岗位卡片
    const cards = document.querySelectorAll('.job-card-wrap, .job-card-box');
    return cards.length > 0;
})()
"""

#: 列表是不是"滚动加载"而不是"页码分页"。
JS_IS_SCROLL_LIST = (
    "(() => Boolean(document.querySelector('.page-jobs .job-list-container .rec-job-list'))"
    " || Boolean(document.querySelector('.job-list-container .rec-job-list')) )()"
)

#: 通知站点自己的滚动处理器"该加载下一批了"。
JS_DISPATCH_LIST_SCROLL = "(() => { window.dispatchEvent(new Event('scroll')); return true; })()"

#: 列表卡片 → 数组。缺 href 的卡片直接跳过（不产生"没有来源地址"的行）。
JS_EXTRACT_LIST = """
(() => {
    // 列表卡片 → 岗位数组
    const cards = document.querySelectorAll('.job-card-wrap');
    const jobs = [];
    cards.forEach((wrap) => {
        const box = wrap.querySelector('.job-card-box') || wrap;
        const nameEl = box.querySelector('.job-name a, .job-name');
        const href = nameEl ? nameEl.getAttribute('href') : '';
        if (!nameEl || !href) return;
        const tags = Array.from(box.querySelectorAll('.tag-list li')).map((t) => t.textContent.trim()).filter(Boolean);
        const companyEl = box.querySelector('.company-name, .boss-name');
        const locationEl = box.querySelector('.company-location, .job-area');
        const salaryEl = box.querySelector('.job-salary, .salary');
        jobs.push({
            title: (nameEl.textContent || '').trim(),
            salary: salaryEl ? (salaryEl.textContent || '').trim() : '',
            experience: tags[0] || '',
            education: tags[1] || '',
            tags: tags,
            company: companyEl ? (companyEl.textContent || '').trim() : '',
            location: locationEl ? (locationEl.textContent || '').trim() : '',
            url: href,
        });
    });
    return jobs;
})()
"""

#: 详情页 → 岗位事实。**不含 hr_name / hr_title / hr_active**（见模块说明）。
JS_EXTRACT_DETAIL = """
(() => {
    // 详情页 → 岗位事实（不含任何 HR 个人信息）
    const text = (node) => (node ? (node.textContent || '').trim() : '');
    const info = {};
    info.title = text(document.querySelector('.info-primary .name h1'))
        || text(document.querySelector('.name h1'))
        || (document.title || '').split('-')[0].trim();
    info.salary = text(document.querySelector('.info-primary .salary'))
        || text(document.querySelector('.salary'));
    const tagTexts = Array.from(document.querySelectorAll('.info-primary .tag-list span')).map(text);
    info.experience = tagTexts[0] || '';
    info.education = tagTexts[1] || '';
    info.jd = text(document.querySelector('.job-sec-text, .job-detail-section .job-sec-text'));
    info.url = window.location.pathname;

    // 公司名：侧栏第一个"不是链接文本"的条目；拿不到就从标题的 `_XX招聘` 里取。
    let company = '';
    const companyLinks = document.querySelectorAll('.sider-company .company-info a');
    for (const link of companyLinks) {
        const value = text(link);
        if (value && !value.includes('http')) { company = value; break; }
    }
    if (!company) {
        const matched = (document.title || '').match(/_(.+?)招聘/);
        company = matched ? matched[1] : '';
    }
    info.company = company;

    // 公司规模 / 行业：带"人"的是规模，其余第一个当行业。
    let size = '';
    let industry = '';
    document.querySelectorAll('.sider-company .res-industry-item, .company-info-item').forEach((tag) => {
        const value = text(tag);
        if (!value) return;
        if (value.includes('人')) { size = value; } else if (!industry) { industry = value; }
    });
    info.company_size = size;
    info.company_industry = industry;

    // 招聘类型：页面文字里的"校招 / 社招"是最稳的信号。
    const pageText = [info.title, info.jd, text(document.querySelector('.job-sec-text'))].join(' ');
    info.recruitment_type = /校招|校园招聘|应届|毕业生|管培生/.test(pageText)
        ? 'campus'
        : (/社招|社会招聘/.test(pageText) ? 'experienced' : 'unknown');
    return info;
})()
"""

#: 风控体检（2026-12-16 重写）：先看结构证据（是否被跳到登录页 / 登录弹层 / 验证码元素），
#: 再看文字。文字证据只在"页面没有正常内容"时才采信，避免正常页面上出现"验证码登录"被误判。
#:
#: 为什么要在脚本里先判 URL：以前只有脚本报出 captcha 才去查地址栏，登录页要是没出现
#: "验证码"字样（或者登录框是盖在列表上的弹层、地址栏根本没变），就会一路读空列表
#: 当成"没有岗位"——既不弹窗也不报错，任务静默 0 条，看着就像卡死了。
JS_DETECT_RISK = r"""
(() => {
    const text = ((document.body && document.body.innerText) || '').slice(0, 10000);
    const url = String(location.href || '');
    const path = String(location.pathname || '');
    const title = String(document.title || '');
    const hasExpectedContent = Boolean(document.querySelector(
        '.job-card-wrap, .job-sec-text, .job-detail, .job-primary, .info-primary, .job-list-box'
    ));
    const visible = (el) => {
        if (!el) return false;
        if (el.getClientRects && el.getClientRects().length === 0) return false;
        const style = window.getComputedStyle ? window.getComputedStyle(el) : null;
        return !style || (style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0');
    };
    const firstVisible = (selectors) => {
        for (const sel of selectors) {
            let nodes = [];
            try { nodes = Array.from(document.querySelectorAll(sel)); } catch (e) { continue; }
            for (const node of nodes) { if (visible(node)) return sel; }
        }
        return '';
    };

    // 1) 登录墙：未登录时 BOSS 把搜索页跳到 /web/user/...（地址栏证据最硬）
    if (path === '/web/user' || path.indexOf('/web/user/') === 0) {
        return {risk: 'login_required', evidence: 'login_url'};
    }
    // 2) 登录弹层：搜索页地址没变，但盖了一层登录框（只看可见元素，隐藏的模板不算）
    const loginSel = firstVisible([
        '.login-dialog', '.boss-login-dialog', '.login-register-dialog',
        '.login-form-wrap', '.sign-form-wrap', '[class*="login-dialog"]',
        '.dialog-wrap .sign-form', '.sign-in-wrap', '.login-box', '.boss-login',
        '[class*="sign-in-container"]', 'iframe[src*="login.zhipin"]',
    ]);
    if (loginSel) {
        return {risk: 'login_required', evidence: 'login_dialog'};
    }

    // 3) 验证码 / 安全验证（滑块、点选、geetest、云盾、极验风控页…）
    const captchaSel = firstVisible([
        '.geetest_panel', '.geetest_popup_box', '.geetest_holder', '.geetest_mask', '.geetest_box',
        '[class*="captcha"]', '[id*="captcha"]',
        'iframe[src*="captcha"]', 'iframe[src*="verify"]', 'iframe[src*="geetest"]', 'iframe[src*="yidun"]',
        '.verify-wrap', '.verify-box', '.security-verify', '.slider-verify', '.verify-slider',
        '.verify-img-panel', '.verify-move-block', '.captcha-wrap', '.sec-verify', '.boss-verify',
        '.yidun', '.yidun_popup', '.yidun_panel', '.yidun_intellisense',
        '.nc-container', '.nc_wrapper', '#nc_1_wrapper',
    ]);
    if (captchaSel) {
        return {risk: 'captcha', evidence: 'captcha_element'};
    }
    if (/captcha|security-check|\\/verify/i.test(url)) {
        return {risk: 'captcha', evidence: 'captcha_url'};
    }
    // 强文字证据：这些说法几乎只在验证码/人机验证页出现，哪怕页面还残留着正常内容也要判。
    if (/请完成(?:安全|人机|下方)?验证|拖动滑块完成验证|按住滑块|点击按钮开始验证|请完成下方验证/.test(text)) {
        return {risk: 'captcha', evidence: 'captcha_text_strong'};
    }

    // 4) 封禁/拦截类地址 + 标题
    const parsed = new URL(url);
    const blockedPath = /(?:^|\\/)(?:403|forbidden|access-denied)(?:\\/|$)/i.test(parsed.pathname);
    const blockedStatus = Array.from(parsed.searchParams).some(([key, value]) =>
        /^(?:code|status|error|error_code|status_code)$/i.test(key)
        && /^(?:403|forbidden|access-denied)$/i.test(value)
    );
    if (blockedPath || blockedStatus) {
        return {risk: 'blocked', evidence: 'blocked_url'};
    }
    const headTitle = title.trim();
    if (/账号异常|账号受限|账号被封|账号已被封|帐号异常|帐号受限|账号存在风险|账号被限制|账号被冻结/.test(headTitle)) {
        return {risk: 'account_risk', evidence: 'account_risk_title'};
    }
    if (/^(?:403(?:\\s+forbidden)?|forbidden|access denied|访问被拒绝)/i.test(headTitle)) {
        return {risk: 'blocked', evidence: 'blocked_title'};
    }

    // 5) 文字证据：只有页面没有正常内容时才采信
    if (!hasExpectedContent && /验证码|安全验证|访问验证|完成验证|滑动验证|拖动滑块/.test(text)) {
        return {risk: 'captcha', evidence: 'captcha_page'};
    }
    if (!hasExpectedContent && /账号异常|账号受限|账号被封|账号存在风险|解锁账号/.test(text)) {
        return {risk: 'account_risk', evidence: 'account_risk_page'};
    }
    if (!hasExpectedContent && /(?:^|\\n)\\s*403(?:\\s+forbidden)?\\s*(?:\\n|$)/i.test(text)) {
        return {risk: 'blocked', evidence: 'blocked_page'};
    }
    if (!hasExpectedContent && /访问被拒绝/.test(text)) {
        return {risk: 'blocked', evidence: 'blocked_page'};
    }
    if (
        !hasExpectedContent
        && /操作频繁|访问频繁|请求频繁|操作过于频繁|稍后再试|频率限制|访问人数过多|系统繁忙/.test(text)
    ) {
        return {risk: 'rate_limit', evidence: 'rate_limit_page'};
    }
    if (!hasExpectedContent && /请先登录|请重新登录|登录已失效|登录已过期/.test(text)) {
        return {risk: 'login_required', evidence: 'login_text'};
    }
    return {risk: null};
})()
"""

__all__ = [
    "BOSS_HOST",
    "JS_DETECT_RISK",
    "JS_DISPATCH_LIST_SCROLL",
    "JS_EXTRACT_DETAIL",
    "JS_EXTRACT_LIST",
    "JS_IS_SCROLL_LIST",
    "JS_PAGE_URL",
    "JS_SEARCH_READY",
    "LIST_CONTAINER_SELECTOR",
    "SEARCH_URL",
    "filter_query",
    "job_id_from_url",
    "public_job_url",
    "search_url",
]
