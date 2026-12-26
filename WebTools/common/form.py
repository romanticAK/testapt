# -*- coding: utf-8 -*-
"""表单通用操作。"""

import os


def click_radio(page, label, timeout=5000):
    """按可见文本点击单选/复选项。"""
    item = page.get_by_text(label, exact=True).first
    item.wait_for(state="visible", timeout=timeout)
    item.click()
    return True


def fill_by_label(page, label, value, timeout=5000):
    """按 label 文本填写输入框（适配 label 与 input 相邻的常见结构）。"""
    field = page.get_by_label(label, exact=False).first
    field.wait_for(state="visible", timeout=timeout)
    field.fill(value)
    return True


def upload_file(page, file_path, button="本地上传"):
    """上传文件：优先直接 set_input_files，失败则走文件选择器。"""
    if not os.path.exists(file_path):
        raise FileNotFoundError("文件不存在：%s" % file_path)
    try:
        page.wait_for_selector('input[type="file"]', state="attached", timeout=8000)
        page.set_input_files('input[type="file"]', file_path)
        return True
    except Exception:
        with page.expect_file_chooser(timeout=10000) as fc:
            page.get_by_role("button", name=button).first.click()
        fc.value.set_files(file_path)
        return True


def select_option(page, label, option_text, timeout=5000):
    """选择下拉项（原生 select）。"""
    page.get_by_label(label, exact=False).first.select_option(
        label=option_text, timeout=timeout
    )
    return True
