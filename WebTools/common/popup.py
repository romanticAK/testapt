# -*- coding: utf-8 -*-
"""弹窗/确认框通用处理（各系统文案差异用参数传入）。"""


def click_text(page, text, timeout=5000, force=False):
    """按可见文本点击第一个匹配元素。"""
    locator = page.get_by_text(text, exact=False).first
    locator.wait_for(state="visible", timeout=timeout)
    locator.click(force=force)
    return True


def close_msgbox(page, timeout=3000):
    """关闭 el-message-box / 通用确认框（点取消）。"""
    for text in ("取消", "关闭"):
        try:
            btn = page.get_by_role("button", name=text).first
            if btn.is_visible(timeout=1000):
                btn.click()
                return True
        except Exception:
            continue
    return False


def dismiss_popups(page, texts=None, timeout=2000):
    """依次尝试点击"不再提醒"类弹窗按钮，失败忽略。"""
    for text in texts or ("下次不再提醒", "我知道了", "下次了解，继续手工填表"):
        try:
            page.get_by_text(text, exact=False).first.click(timeout=timeout)
            page.wait_for_timeout(500)
        except Exception:
            continue


def click_confirm_in_dialog(page, texts=None, timeout=5000):
    """点击弹窗内的确定按钮，失败用 JS 兜底。"""
    for text in texts or ("确定", "确认", "提交", "通过"):
        try:
            btn = page.get_by_role("button", name=text).first
            if btn.is_visible(timeout=1000):
                btn.click(force=True)
                return True
        except Exception:
            continue
    try:
        page.evaluate(
            """() => {
                const nodes = [...document.querySelectorAll('button,.el-button,.m-btn')];
                const target = nodes.find(n => /确定|确认|提交/.test(n.innerText) && n.offsetParent);
                if (target) { target.click(); return true; }
                return false;
            }"""
        )
        return True
    except Exception:
        return False
