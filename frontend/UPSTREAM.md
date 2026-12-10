# RAGFlow 复用

上游版本 `60c4596adaede7c4f66e59121940cc2bea1171a9`，Apache-2.0。许可证及被复用文件的版权声明随源码保存。[RAGFlow 源码](https://github.com/infiniflow/ragflow/tree/60c4596adaede7c4f66e59121940cc2bea1171a9) · [许可证](LICENSE.upstream)

复用 `web/src/components` 的 ListPageCard、Button、Card、Textarea。保留 ReferenceDocumentList 的卡片和预览交互，将上游文档模型和 PDF 抽屉改为 Spring 返回的带版本引用与安全摘录，使用浏览器原生对话框。

上游完整知识库和会话页面依赖其文档、身份、检索与引用服务。这里将复用组件接入 Java 角色权限、知识库、零售 REST、SSE 和 MCP。
