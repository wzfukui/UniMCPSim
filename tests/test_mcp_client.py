#!/usr/bin/env python3
"""
MCP客户端测试 - 测试MCP协议交互
测试list tools、执行动作模拟
"""

import os
import sys
import json
import httpx
from typing import Optional

# 添加父目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import db_manager, Token


def tool_call_ok(message):
    """Legacy 将业务结果放在 content[0].text，外层 result 也可能包着参数或权限错误。"""
    if message.get("jsonrpc") != "2.0" or message.get("id") != 2 or "error" in message:
        return False
    result = message.get("result")
    if not isinstance(result, dict) or result.get("isError"):
        return False
    content = result.get("content")
    if (not isinstance(content, list) or not content or not isinstance(content[0], dict)
            or content[0].get("type") != "text" or not isinstance(content[0].get("text"), str)):
        return False
    try:
        body = json.loads(content[0]["text"])
    except json.JSONDecodeError:
        return False
    return (isinstance(body, dict) and bool(body) and "error" not in body
            and body.get("success") is not False
            and isinstance(body.get("code", 200), int) and body.get("code", 200) < 400)


class MCPClientTester:
    """MCP客户端测试器"""

    def __init__(self, base_url: str = "http://localhost:9090"):
        self.base_url = base_url
        self.token = None
        self.passed_tests = 0
        self.failed_tests = 0
        self.skipped_tests = 0

    def get_valid_token(self) -> Optional[str]:
        """从数据库获取一个有效的Token"""
        print("\n获取有效Token...")
        session = db_manager.get_session()
        try:
            # 查找第一个启用的Token
            token = session.query(Token).filter_by(enabled=True).first()
            if token:
                print("✅ 找到可用Token")
                return token.token
            else:
                print("❌ 未找到可用Token")
                return None
        finally:
            session.close()

    def test_mcp_list_tools(self) -> bool:
        """测试1: MCP list tools"""
        print("\n" + "="*60)
        print("测试1: MCP List Tools")
        print("="*60)

        if not self.token:
            print("❌ 没有可用Token，跳过测试")
            self.failed_tests += 1
            return False

        print("\n1.1 测试获取工具列表...")
        try:
            # 使用正确的应用路径
            url = f"{self.base_url}/ThreatIntelligence/Threatbook?token={self.token}"
            headers = {
                "Content-Type": "application/json",
                "Accept": "text/event-stream"  # SSE格式
            }

            payload = {
                "jsonrpc": "2.0",
                "method": "tools/list",
                "id": 1
            }

            with httpx.Client(timeout=30.0) as client:
                response = client.post(url, json=payload, headers=headers)

                if response.status_code == 200:
                    # 解析SSE响应
                    response_text = response.text
                    # SSE格式: "event: message\ndata: {...}\n\n"
                    if "data: " in response_text:
                        json_str = response_text.split("data: ")[1].strip()
                        result = json.loads(json_str)
                    else:
                        result = response.json()

                    if ("error" not in result and isinstance(result.get("result", {}).get("tools"), list)
                            and result["result"]["tools"]):
                        tools = result['result']['tools']
                        print(f"✅ 成功获取工具列表")
                        print(f"   工具数量: {len(tools)}")

                        # 显示前几个工具
                        if len(tools) > 0:
                            print("\n   前5个工具:")
                            for tool in tools[:5]:
                                print(f"   - {tool.get('name', 'unknown')}")
                                if 'description' in tool:
                                    desc = tool['description'][:60]
                                    print(f"     描述: {desc}...")

                        self.passed_tests += 1
                    else:
                        print("❌ 响应格式错误，缺少tools字段")
                        self.failed_tests += 1
                        return False
                else:
                    print(f"❌ 请求失败: {response.status_code}")
                    self.failed_tests += 1
                    return False

        except Exception as e:
            print(f"❌ 测试异常: {type(e).__name__}")
            self.failed_tests += 1
            return False

        return True

    def test_mcp_execute_action(self) -> bool:
        """测试2: MCP直接调用工具（独立测试）"""
        print("\n" + "="*60)
        print("测试2: MCP直接调用工具")
        print("="*60)
        print("说明: 测试在已知工具名称的情况下直接调用")

        if not self.token:
            print("❌ 没有可用Token，跳过测试")
            self.failed_tests += 1
            return False

        print("\n2.1 直接调用工具（已知名称）...")
        try:
            url = f"{self.base_url}/ThreatIntelligence/Threatbook?token={self.token}"
            headers = {
                "Content-Type": "application/json",
                "Accept": "text/event-stream"
            }

            # 直接调用已知的工具名称
            payload = {
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {
                    "name": "query_ip_threat_intel",
                    "arguments": {
                        "ip_address": "192.0.2.100"
                    }
                },
                "id": 2
            }

            with httpx.Client(timeout=30.0) as client:
                response = client.post(url, json=payload, headers=headers)

                if response.status_code == 200:
                    response_text = response.text
                    if "data: " in response_text:
                        json_str = response_text.split("data: ")[1].strip()
                        result = json.loads(json_str)
                    else:
                        result = response.json()

                    if tool_call_ok(result):
                        print("✅ 工具直接调用成功")
                        self.passed_tests += 1
                    else:
                        print("❌ 工具调用失败或响应格式错误")
                        self.failed_tests += 1
                        return False
                else:
                    print(f"❌ 请求失败: {response.status_code}")
                    self.failed_tests += 1
                    return False

        except Exception as e:
            print(f"❌ 测试异常: {type(e).__name__}")
            self.failed_tests += 1
            return False

        return True

    def test_mcp_multiple_products(self) -> bool:
        """测试3: MCP核心流程验证（精简版）"""
        print("\n" + "="*60)
        print("测试3: MCP核心流程验证")
        print("="*60)
        print("说明: 只测试一个应用，验证MCP核心功能即可")

        if not self.token:
            print("❌ 没有可用Token，跳过测试")
            self.failed_tests += 1
            return False

        # 只测试一个应用即可验证系统功能
        print("\n3.1 完整MCP流程测试: ThreatBook威胁情报查询")

        url = f"{self.base_url}/ThreatIntelligence/Threatbook?token={self.token}"
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream"
        }

        with httpx.Client(timeout=30.0) as client:
            try:
                # 步骤1: List Tools
                print("   步骤1: 获取可用工具列表...")
                list_payload = {
                    "jsonrpc": "2.0",
                    "method": "tools/list",
                    "id": 1
                }

                response = client.post(url, json=list_payload, headers=headers)
                if response.status_code != 200:
                    print(f"   ❌ List tools失败: {response.status_code}")
                    self.failed_tests += 1
                    return False

                response_text = response.text
                if "data: " in response_text:
                    json_str = response_text.split("data: ")[1].strip()
                    result = json.loads(json_str)
                else:
                    result = response.json()

                tools = result.get('result', {}).get('tools', [])
                print(f"   ✅ 成功获取 {len(tools)} 个工具")

                if len(tools) == 0:
                    print("   ❌ 未找到任何工具")
                    self.failed_tests += 1
                    return False

                # 使用内置模板定义的 IP 查询参数，不依赖工具列表的顺序。
                tool_name = "query_ip_threat_intel"
                if not any(tool.get("name") == tool_name for tool in tools):
                    print("   ❌ 缺少 IP 查询工具")
                    self.failed_tests += 1
                    return False
                print(f"   步骤2: 调用工具 '{tool_name}'...")

                call_payload = {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "params": {
                        "name": tool_name,
                        "arguments": {
                            "ip_address": "192.0.2.100"
                        }
                    },
                    "id": 2
                }

                response = client.post(url, json=call_payload, headers=headers)
                if response.status_code != 200:
                    print(f"   ❌ 工具调用失败: {response.status_code}")
                    self.failed_tests += 1
                    return False

                response_text = response.text
                if "data: " in response_text:
                    json_str = response_text.split("data: ")[1].strip()
                    result = json.loads(json_str)
                else:
                    result = response.json()

                if tool_call_ok(result):
                    print(f"   ✅ 工具调用成功")
                    print(f"   ✅ 完整MCP流程验证通过")
                    self.passed_tests += 1
                else:
                    print("   ❌ 工具调用失败或响应格式错误")
                    self.failed_tests += 1
                    return False

            except Exception as e:
                print(f"   ❌ 测试异常: {type(e).__name__}")
                self.failed_tests += 1
                return False

        return True

    def test_mcp_resources_list(self) -> bool:
        """测试4: MCP resources/list (可选功能)"""
        print("\n" + "="*60)
        print("测试4: MCP Resources List (可选功能)")
        print("="*60)

        if not self.token:
            print("❌ 没有可用Token")
            self.failed_tests += 1
            return False

        try:
            url = f"{self.base_url}/ThreatIntelligence/Threatbook"
            payload = {"jsonrpc": "2.0", "method": "resources/list", "id": 100}
            with httpx.Client(timeout=30.0) as client:
                response = client.post(url, params={"token": self.token}, json=payload,
                                       headers={"Accept": "text/event-stream"})
            if response.status_code != 200:
                print(f"❌ 请求失败: {response.status_code}")
                self.failed_tests += 1
                return False

            data = next((line[5:].strip() for line in response.text.splitlines()
                         if line.startswith("data:")), None)
            message = json.loads(data) if data is not None else response.json()
            if message.get("jsonrpc") != "2.0" or message.get("id") != payload["id"]:
                raise ValueError("响应版本或请求编号不符")
            if "error" in message:
                error = message["error"]
                if ("result" not in message and isinstance(error, dict)
                        and error.get("code") == -32601 and isinstance(error.get("message"), str)):
                    print("⏭ 未实现可选的 resources/list，跳过")
                    self.skipped_tests += 1
                    return True
                raise ValueError("资源查询返回错误")
            resources = message["result"]["resources"]
            if not isinstance(resources, list) or not all(
                isinstance(item, dict) and isinstance(item.get("name"), str)
                and isinstance(item.get("uri"), str) for item in resources
            ):
                raise ValueError("资源列表格式错误")
            print(f"✅ 成功获取资源列表，数量: {len(resources)}")
            self.passed_tests += 1
            return True
        except Exception as exc:
            # HTTP 异常可能附带含 Token 的 URL。
            print(f"❌ 资源查询失败: {type(exc).__name__}")
            self.failed_tests += 1
            return False

    def run_all_tests(self) -> bool:
        """运行所有测试"""
        print("\n" + "#"*60)
        print("# UniMCPSim MCP客户端测试")
        print("#"*60)

        # 获取Token
        self.token = self.get_valid_token()

        if not self.token:
            print("\n❌ 无法获取有效Token，测试终止")
            print("请确保数据库中存在启用的Token")
            print("提示: 可以通过Admin界面创建Token")
            return False

        # 运行测试
        self.test_mcp_list_tools()
        self.test_mcp_execute_action()
        self.test_mcp_multiple_products()
        self.test_mcp_resources_list()

        # 输出总结
        print("\n" + "="*60)
        print("测试总结")
        print("="*60)
        total = self.passed_tests + self.failed_tests + self.skipped_tests
        print(f"总测试数: {total}")
        print(f"✅ 通过: {self.passed_tests}")
        print(f"❌ 失败: {self.failed_tests}")
        print(f"⏭ 跳过: {self.skipped_tests}")

        if self.failed_tests == 0:
            print("\n已执行的测试均通过")
        else:
            print(f"\n⚠️ 有 {self.failed_tests} 个测试失败")

        return self.failed_tests == 0


def main():
    """主函数"""
    # 检查MCP服务器是否运行
    print("检查MCP服务器是否运行在 http://localhost:9090 ...")
    try:
        response = httpx.get("http://localhost:9090/health", timeout=5)
        print("✅ MCP服务器正在运行\n")
    except Exception as e:
        print(f"❌ 无法连接到MCP服务器: {e}")
        print("请先运行: ./start_servers.sh 或 python start_servers.py")
        return 1

    # 运行测试
    tester = MCPClientTester()
    success = tester.run_all_tests()

    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
