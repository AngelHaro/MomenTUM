import Foundation
import SwiftUI

struct ModelWindow: View {
    @State private var prompt = ""
    @State private var answer = ""
    @State private var running = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Prompt").font(.headline)
            TextEditor(text: $prompt).accessibilityLabel("Prompt").frame(minHeight: 90)
            Button(running ? "Generating…" : "Generate") {
                let question = prompt
                running = true
                answer = ""
                Task {
                    answer = await Task.detached { generate(question) }.value
                    running = false
                }
            }.disabled(running || prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            ScrollView { Text(answer).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
        }.padding().frame(minWidth: 520, minHeight: 360)
    }
}

private func generate(_ question: String) -> String {
    guard let model = Bundle.main.url(forResource: "model", withExtension: "gguf"),
          let runtime = Bundle.main.url(forAuxiliaryExecutable: "llama-cli"),
          let system = Bundle.main.url(forResource: "system", withExtension: "txt") else {
        return "The installed app is missing its model or inference runtime."
    }
    let task = Process()
    let output = Pipe()
    task.executableURL = runtime
    task.arguments = ["-m", model.path, "-c", "2048", "-n", "256", "--temp", "0",
                      "--single-turn", "--simple-io", "--no-display-prompt", "-sysf", system.path, "-p", question]
    task.standardInput = FileHandle.nullDevice
    task.standardOutput = output
    task.standardError = FileHandle.nullDevice
    do {
        try task.run()
        let data = output.fileHandleForReading.readDataToEndOfFile()
        task.waitUntilExit()
        guard task.terminationStatus == 0 else { return "Inference failed (exit \(task.terminationStatus))." }
        return String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
    } catch { return error.localizedDescription }
}

@main
struct ModelChat: App {
    var body: some Scene { WindowGroup("MomenTUM Model") { ModelWindow() } }
}
