import CryptoKit
import Foundation

let args = CommandLine.arguments
guard args.count == 4, let key = Data(base64Encoded: args[2]),
      let signature = Data(base64Encoded: args[3]) else { exit(1) }
let verifier = try Curve25519.Signing.PublicKey(rawRepresentation: key)
let archive = try Data(contentsOf: URL(fileURLWithPath: args[1]), options: .mappedIfSafe)
guard verifier.isValidSignature(signature, for: archive) else { exit(1) }
