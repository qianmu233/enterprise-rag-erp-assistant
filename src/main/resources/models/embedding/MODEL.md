# 本地嵌入模型

- 模型：`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`
- 上游修订：`e8f8c211226b894fcb81acc59f3b34ba3efd5f42`
- ONNX 文件：`onnx/model_quint8_avx2.onnx`
- ONNX SHA-256：`98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f`
- tokenizer SHA-256：`2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8`
- 输出维度：384
- 最大输入长度：128 token
- 池化方式：attention-mask 平均池化
- 运行要求：x86-64 CPU 支持 AVX2
- 许可证：Apache-2.0

模型与分词器固定为同一上游修订。源码发布中保留资产标识与许可，两份文件在构建前由 `python scripts/fetch_embedding_model.py` 下载到当前目录并校验 SHA-256。零售 BAT 和 Dockerfile 都调用同一脚本。已有校验匹配的文件可离线复用，Maven 的 `EmbeddingModelResourceTest` 再次检查打包资源。替换任一资产需要同步更新校验值和 `EmbeddingModelMetadata.CURRENT_MODEL_ID`，并重新索引受管文档。
