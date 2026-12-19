// Offline encoder. Input is a JSON array on stdin. Output is row-major Float32.
import Foundation
import NaturalLanguage

guard let model = NLEmbedding.sentenceEmbedding(for: .simplifiedChinese, revision: 1),
      model.dimension == 640,
      let rows = try? JSONDecoder().decode([String].self, from: FileHandle.standardInput.readDataToEndOfFile()),
      rows.count <= 514 else { exit(2) }
var data = Data()
for text in rows {
    let vector: [Float] = autoreleasepool {
        guard let values = model.vector(for: text), values.count == model.dimension else {
            return Array(repeating: 0, count: model.dimension)
        }
        let norm = sqrt(values.reduce(0.0) { $0 + $1 * $1 })
        return values.map { Float(norm > 0 ? $0 / norm : 0) }
    }
    vector.withUnsafeBytes { data.append(contentsOf: $0) }
}
FileHandle.standardOutput.write(data)
